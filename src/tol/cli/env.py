# SPDX-FileCopyrightText: 2026 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

"""
Generate an environment file by layering templates containing keeper://
references.

Templates are merged in this order, entries in later files overriding
entries in earlier files (shown for the default .env.dev env file):

    1. <tol-core>/config/.env.dev.template  (central template for all apps)
    2. <tol-core>/config/.env.dev.user      (user override, kept out of git)
    3. .env.dev.template                    (app template)
    4. .env.dev.user                        (user override, kept out of git)

The central layers are skipped when the tol-core repo is not present.

Template values may contain references of the form:

    keeper://<record-uid-or-title>/field/<field-type>
    keeper://<record-uid-or-title>/field/<field-type>[<property>]
    keeper://<record-uid-or-title>/custom_field/<label>

e.g.

    OIDC_CLIENT_SECRET=keeper://AbC123.../field/password
    DB_URI=postgresql://app:keeper://AbC123.../field/password@db-host/app
    POSTGRES_HOST=keeper://AbC123.../field/host[hostName]
    POSTGRES_PORT=keeper://AbC123.../field/host[port]

Compound fields (e.g. the host field on a databaseCredentials record) must
be accessed with a [property] selector naming the part to extract.

References are resolved against your Keeper vault using the keepercommander
library and the persistent login already configured on this machine
(set up once with: keeper shell -> this-device register,
this-device persistent-login on).

Record titles containing spaces or '/' cannot be referenced inline; use the
record UID instead (shown in the vault UI or `keeper list`).
"""

import logging
import os
import re
import sys

import click

KEEPER_REF_RE = re.compile(
    r'keeper://([^/\s]+)/(field|custom_field)/([A-Za-z0-9_.\-]+)(?:\[([A-Za-z0-9_]+)\])?'
)


def _import_keepercommander():
    try:
        from keepercommander import api
        from keepercommander.__main__ import get_params_from_config
        return api, get_params_from_config
    except ImportError:
        click.secho(
            'The keepercommander package is required for this command.\n'
            'Install it with: pip install keepercommander',
            fg='red',
        )
        sys.exit(1)


def keeper_login(config_file):
    """Log in to Keeper using the stored device config (persistent login)."""
    api, get_params_from_config = _import_keepercommander()
    params = get_params_from_config(config_file)
    if not params.user:
        click.secho(
            'No Keeper user found in config. Run `keeper shell` once, log in, then:\n'
            '  this-device register\n'
            '  this-device persistent-login on',
            fg='red',
        )
        sys.exit(1)
    api.login(params)
    if not params.session_token:
        click.secho('Keeper login failed.', fg='red')
        sys.exit(1)
    api.sync_down(params)
    return params


def build_record_index(params):
    """Map record UID and title -> KeeperRecord for every record in the vault."""
    from keepercommander.vault import KeeperRecord

    index = {}
    for uid in params.record_cache:
        record = KeeperRecord.load(params, uid)
        if record is None:
            continue
        index[record.record_uid] = record
        # Title lookup is best-effort; UIDs take precedence over titles.
        if record.title and record.title not in params.record_cache:
            index.setdefault(record.title, record)
    return index


def get_field_value(record, section, name, prop=None):
    """
    Return the string value of a field on a v2 (legacy) or v3 (typed) record.
    For compound field values (e.g. host), prop selects the part to extract
    (e.g. hostName or port).
    """
    from keepercommander.vault import PasswordRecord, TypedRecord

    if isinstance(record, TypedRecord):
        if section == 'field':
            field = record.get_typed_field(name)
        else:  # custom_field: match by label across standard and custom fields
            field = record.get_typed_field(None, label=name)
        if field is None:
            return None
        value = field.get_default_value()
        if isinstance(value, dict):
            if prop is None:
                return None
            part = value.get(prop)
            return str(part) if part not in (None, '') else None
        if prop is not None:
            return None
        if isinstance(value, str) and value:
            return value
        return None

    if isinstance(record, PasswordRecord):
        if prop is not None:
            return None  # legacy records have no compound fields
        if section == 'field':
            builtin = {
                'login': record.login,
                'password': record.password,
                'url': record.link,
                'notes': record.notes,
            }
            return builtin.get(name) or None
        for custom in record.custom:
            if custom.name.casefold() == name.casefold():
                return custom.value or None
        return None

    return None


def render(template_text, record_index):
    """Substitute keeper:// references; return (text, list-of-unresolved-refs)."""
    unresolved = []

    def replace(match):
        ref, record_key, section, name, prop = match.group(0), *match.groups()
        record = record_index.get(record_key)
        value = get_field_value(record, section, name, prop) if record else None
        if value is None:
            unresolved.append(ref)
            return ref
        return value

    return KEEPER_REF_RE.sub(replace, template_text), unresolved


def write_env_file(path, text):
    """Write the env file with owner-only permissions."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as out:
        out.write(text)
    os.chmod(path, 0o600)  # in case the file already existed


ENV_LINE_RE = re.compile(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$')


def parse_template(path, text):
    """Parse one template into a key -> value mapping (comments dropped)."""
    entries = {}
    for line_number, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        match = ENV_LINE_RE.match(line)
        if match is None:
            click.secho(f'{path}:{line_number}: skipping malformed line', fg='yellow')
            continue
        entries[match.group(1)] = match.group(2)
    return entries


def merge_templates(layers):
    """
    Merge template layers into a single key -> value mapping.

    layers is a list of (path, text) in increasing precedence: a key defined
    in a later layer overrides an earlier value but keeps its original
    position (so variables referenced via ${VAR} interpolation stay defined
    before their first use). Comments and blank lines are dropped.
    """
    entries = {}
    for path, text in layers:
        entries.update(parse_template(path, text))
    return entries


def count_masked_references(parsed_layers, entries):
    """
    Count merged keys whose final value has no keeper:// reference although
    an overridden earlier-layer value had one (so nothing is fetched for
    them from Keeper).
    """
    return sum(
        1
        for key, value in entries.items()
        if not KEEPER_REF_RE.search(value)
        and any(
            key in layer_entries and KEEPER_REF_RE.search(layer_entries[key])
            for layer_entries in parsed_layers
        )
    )


def collect_layers(specs):
    """
    Read the template layers that exist.

    specs is a list of (label, path, explicit, note_if_missing); a missing
    explicit path is an error, a missing default path is skipped.
    Returns a list of (path, text).
    """
    layers = []
    for label, path, explicit, note in specs:
        if not os.path.isfile(path):
            if explicit:
                click.secho(f'Cannot read {label}: {path}', fg='red')
                sys.exit(1)
            if note:
                click.echo(f'Skipping {label} ({path} not found).')
            continue
        try:
            with open(path) as f:
                layers.append((path, f.read()))
        except OSError as e:
            click.secho(f'Cannot read {label}: {e}', fg='red')
            sys.exit(1)
    return layers


@click.command()
@click.option(
    '--tol-core',
    'tol_core',
    default='../tol-core',
    type=click.Path(),
    show_default=True,
    help='Location of the tol-core repo holding the central templates.',
)
@click.option(
    '--central-template',
    default=None,
    type=click.Path(),
    help='Central template for all apps. [default: <tol-core>/config/<env-file>.template]',
)
@click.option(
    '--central-user',
    default=None,
    type=click.Path(),
    help='User override of the central template. [default: <tol-core>/config/<env-file>.user]',
)
@click.option(
    '--template',
    default=None,
    type=click.Path(),
    help='App template file. [default: <env-file>.template]',
)
@click.option(
    '--user',
    'user_template',
    default=None,
    type=click.Path(),
    help='User override of the app template. [default: <env-file>.user]',
)
@click.option(
    '--config',
    default=None,
    type=click.Path(),
    help='Keeper Commander config file. [default: ~/.keeper/config.json]',
)
@click.option(
    '--verbose/--no-verbose',
    default=False,
    help='Show keepercommander log output.',
)
@click.pass_context
def env(ctx, tol_core, central_template, central_user, template, user_template, config, verbose):
    """
    Generate the environment file by layering templates and resolving
    keeper:// references against your Keeper vault.

    Templates are merged in this order, later entries overriding earlier
    ones (for the default .env.dev env file):

    \b
      1. <tol-core>/config/.env.dev.template  (central, all apps)
      2. <tol-core>/config/.env.dev.user      (user override, not in git)
      3. .env.dev.template                    (app)
      4. .env.dev.user                        (user override, not in git)

    The central layers are skipped when the tol-core repo is not present.
    The output file is named by the top-level --env-file option.
    """
    env_file = ctx.parent.params['env_file']
    name = os.path.basename(env_file)

    tol_core_present = os.path.isdir(tol_core)
    specs = [
        (
            'central template',
            central_template or os.path.join(tol_core, 'config', f'{name}.template'),
            central_template is not None,
            tol_core_present,
        ),
        (
            'central user override',
            central_user or os.path.join(tol_core, 'config', f'{name}.user'),
            central_user is not None,
            False,
        ),
        (
            'app template',
            template or f'{env_file}.template',
            template is not None,
            True,
        ),
        (
            'app user override',
            user_template or f'{env_file}.user',
            user_template is not None,
            False,
        ),
    ]
    if not tol_core_present and central_template is None and central_user is None:
        click.echo(f'tol-core repo not found at {tol_core}; skipping central templates.')
        specs = specs[2:]

    if not verbose:
        logging.disable(logging.WARNING)

    layers = collect_layers(specs)
    if not layers:
        click.secho('No template files found.', fg='red')
        sys.exit(1)
    click.echo('Merging templates:\n  ' + '\n  '.join(path for path, _ in layers))

    entries = {}
    parsed_layers = [parse_template(path, text) for path, text in layers]
    for layer_entries in parsed_layers:
        entries.update(layer_entries)
    merged_text = ''.join(f'{key}={value}\n' for key, value in entries.items())
    masked = count_masked_references(parsed_layers, entries)

    refs = KEEPER_REF_RE.findall(merged_text)
    if refs:
        click.echo(f'Resolving {len(refs)} secret(s) from Keeper...')
        params = keeper_login(config)
        record_index = build_record_index(params)
        merged_text, unresolved = render(merged_text, record_index)
        if unresolved:
            click.secho(
                'Unresolved Keeper references:\n  ' + '\n  '.join(sorted(set(unresolved))),
                fg='red',
            )
            click.secho(
                'Compound fields (e.g. host) need a part selector, '
                'e.g. keeper://<uid>/field/host[hostName]',
                fg='yellow',
            )
            sys.exit(1)

    header = (
        '# Generated by `tol env` from:\n'
        + ''.join(f'#   {path}\n' for path, _ in layers)
        + '# Do not edit or commit this file.\n'
    )
    write_env_file(env_file, header + merged_text)
    click.secho(
        f'Wrote {env_file}: {len(entries)} variable(s), '
        f'{len(refs)} secret(s) resolved from Keeper.',
        fg='green',
    )
    if masked:
        click.secho(
            f'{masked} keeper:// reference(s) were overridden by later '
            'template layers and not fetched from Keeper.',
            fg='yellow',
        )
