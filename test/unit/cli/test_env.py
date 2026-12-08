# SPDX-FileCopyrightText: 2026 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

import importlib
import logging
import os
import stat
from unittest.mock import Mock

from click.testing import CliRunner

import pytest


cli_module = importlib.import_module('tol.cli.cli')
env_module = importlib.import_module('tol.cli.env')


@pytest.fixture(autouse=True)
def reset_logging_disable():
    yield
    logging.disable(logging.NOTSET)


@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    """An app directory with a sibling tol-core repo, as cwd."""
    (tmp_path / 'tol-core' / 'config').mkdir(parents=True)
    app = tmp_path / 'myapp'
    app.mkdir()
    monkeypatch.chdir(app)
    return tmp_path


def fake_get_field_value(record, section, name, prop=None):
    """Resolve fields from a plain dict pretending to be a Keeper record."""
    value = record.get(name)
    if isinstance(value, dict):
        return value.get(prop) if prop is not None else None
    if prop is not None:
        return None
    return value


@pytest.fixture
def mock_keeper(monkeypatch):
    """Mock out Keeper: login, vault index and field resolution."""
    records = {
        'UID1': {
            'password': 's3cret',
            'login': 'quasar',
            'host': {'hostName': 'db-host', 'port': '5432'},
        },
    }
    login = Mock(return_value=Mock(name='params'))
    monkeypatch.setattr(env_module, 'keeper_login', login)
    monkeypatch.setattr(env_module, 'build_record_index', Mock(return_value=records))
    monkeypatch.setattr(env_module, 'get_field_value', fake_get_field_value)
    return login


def read_env_vars(path):
    """Parse KEY=VALUE lines of a generated env file, ignoring comments."""
    return dict(
        line.split('=', 1)
        for line in path.read_text().splitlines()
        if line and not line.startswith('#')
    )


def test_merge_templates_later_layers_override_but_keep_position():
    layers = [
        ('a', 'FIRST=1\nSECOND=2\n'),
        ('b', '# comment\n\nSECOND=overridden\nTHIRD=3\n'),
    ]
    entries = env_module.merge_templates(layers)
    assert entries == {'FIRST': '1', 'SECOND': 'overridden', 'THIRD': '3'}
    assert list(entries) == ['FIRST', 'SECOND', 'THIRD']


def test_merge_templates_accepts_export_prefix_and_skips_malformed():
    entries = env_module.merge_templates([('a', 'export KEY=value\nnot a valid line\n')])
    assert entries == {'KEY': 'value'}


def test_render_resolves_plain_compound_and_embedded_references(monkeypatch):
    monkeypatch.setattr(env_module, 'get_field_value', fake_get_field_value)
    index = {'UID1': {'password': 'p@ss', 'host': {'hostName': 'db', 'port': '5432'}}}
    text, unresolved = env_module.render(
        'A=keeper://UID1/field/password\n'
        'B=keeper://UID1/field/host[hostName]\n'
        'C=postgresql://app:keeper://UID1/field/password@keeper://UID1/field/host[hostName]'
        ':keeper://UID1/field/host[port]/app\n',
        index,
    )
    assert 'A=p@ss' in text
    assert 'B=db' in text
    assert 'C=postgresql://app:p@ss@db:5432/app' in text
    assert unresolved == []


def test_render_reports_unresolved_references(monkeypatch):
    monkeypatch.setattr(env_module, 'get_field_value', fake_get_field_value)
    index = {'UID1': {'host': {'hostName': 'db'}}}
    text, unresolved = env_module.render(
        'A=keeper://UID1/field/host\n'          # compound without selector
        'B=keeper://UID1/field/host[nope]\n'    # unknown property
        'C=keeper://MISSING/field/password\n',  # unknown record
        index,
    )
    assert sorted(unresolved) == [
        'keeper://MISSING/field/password',
        'keeper://UID1/field/host',
        'keeper://UID1/field/host[nope]',
    ]
    assert 'A=keeper://UID1/field/host' in text  # left intact on failure


def test_env_merges_all_four_layers_in_order(runner, app_dir, mock_keeper):
    (app_dir / 'tol-core' / 'config' / '.env.dev.template').write_text(
        'ENVIRONMENT=dev\nQUASAR_URL=https://quasar\nPOSTGRES_USER=central\n'
    )
    (app_dir / 'tol-core' / 'config' / '.env.dev.user').write_text(
        'QUASAR_URL=http://localhost:3000\n'
    )
    (app_dir / 'myapp' / '.env.dev.template').write_text(
        'POSTGRES_USER=app\nAPP_ONLY=yes\n'
    )
    (app_dir / 'myapp' / '.env.dev.user').write_text(
        'APP_ONLY=overridden\n'
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {
        'ENVIRONMENT': 'dev',
        'QUASAR_URL': 'http://localhost:3000',
        'POSTGRES_USER': 'app',
        'APP_ONLY': 'overridden',
    }
    mock_keeper.assert_not_called()


def test_env_resolves_keeper_references_from_any_layer(runner, app_dir, mock_keeper):
    (app_dir / 'tol-core' / 'config' / '.env.dev.template').write_text(
        'POSTGRES_PASSWORD=keeper://UID1/field/password\n'
    )
    (app_dir / 'myapp' / '.env.dev.template').write_text(
        'POSTGRES_HOST=keeper://UID1/field/host[hostName]\n'
        'POSTGRES_PORT=keeper://UID1/field/host[port]\n'
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {
        'POSTGRES_PASSWORD': 's3cret',
        'POSTGRES_HOST': 'db-host',
        'POSTGRES_PORT': '5432',
    }
    mock_keeper.assert_called_once()


def test_env_user_override_of_secret_skips_keeper(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.template').write_text(
        'POSTGRES_PASSWORD=keeper://UID1/field/password\n'
    )
    (app_dir / 'myapp' / '.env.dev.user').write_text(
        'POSTGRES_PASSWORD=anything\n'
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {'POSTGRES_PASSWORD': 'anything'}
    mock_keeper.assert_not_called()
    assert '0 secret(s) resolved from Keeper' in result.output
    assert '1 keeper:// reference(s) were overridden' in result.output


def test_env_reports_resolved_and_masked_counts(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.template').write_text(
        'POSTGRES_PASSWORD=keeper://UID1/field/password\n'
        'POSTGRES_USER=keeper://UID1/field/login\n'
        'ELASTIC_PASSWORD=keeper://UID1/field/password\n'
    )
    (app_dir / 'myapp' / '.env.dev.user').write_text(
        'POSTGRES_PASSWORD=local\nPOSTGRES_USER=me\n'
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    assert '1 secret(s) resolved from Keeper' in result.output
    assert '2 keeper:// reference(s) were overridden' in result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {
        'POSTGRES_PASSWORD': 'local',
        'POSTGRES_USER': 'me',
        'ELASTIC_PASSWORD': 's3cret',
    }


def test_env_ref_overridden_by_another_ref_is_not_masked(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.template').write_text(
        'POSTGRES_PASSWORD=keeper://UID1/field/password\n'
    )
    (app_dir / 'myapp' / '.env.dev.user').write_text(
        'POSTGRES_PASSWORD=keeper://UID1/field/login\n'
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    assert '1 secret(s) resolved from Keeper' in result.output
    assert 'overridden' not in result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {'POSTGRES_PASSWORD': 'quasar'}


def test_env_skips_central_layers_when_tol_core_missing(runner, app_dir, mock_keeper):
    (app_dir / 'tol-core' / 'config' / '.env.dev.template').write_text('CENTRAL=yes\n')
    (app_dir / 'myapp' / '.env.dev.template').write_text('APP=yes\n')
    result = runner.invoke(cli_module.cli, ['env', '--tol-core', str(app_dir / 'nowhere')])
    assert result.exit_code == 0, result.output
    assert 'skipping central templates' in result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {'APP': 'yes'}


def test_env_explicit_missing_template_is_an_error(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.template').write_text('APP=yes\n')
    result = runner.invoke(
        cli_module.cli, ['env', '--central-template', str(app_dir / 'nowhere.template')]
    )
    assert result.exit_code == 1
    assert 'Cannot read central template' in result.output
    assert not (app_dir / 'myapp' / '.env.dev').exists()


def test_env_explicit_template_locations_are_used(runner, app_dir, mock_keeper):
    elsewhere = app_dir / 'elsewhere'
    elsewhere.mkdir()
    (elsewhere / 'central.template').write_text('CENTRAL=yes\n')
    (elsewhere / 'app.template').write_text('APP=yes\n')
    (elsewhere / 'app.user').write_text('APP=overridden\n')
    result = runner.invoke(cli_module.cli, [
        'env',
        '--central-template', str(elsewhere / 'central.template'),
        '--template', str(elsewhere / 'app.template'),
        '--user', str(elsewhere / 'app.user'),
    ])
    assert result.exit_code == 0, result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {
        'CENTRAL': 'yes',
        'APP': 'overridden',
    }


def test_env_errors_when_no_templates_found(runner, app_dir, mock_keeper):
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 1
    assert 'No template files found' in result.output


def test_env_unresolved_reference_fails_with_hint(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.template').write_text(
        'POSTGRES_HOST=keeper://UID1/field/host\n'  # compound without selector
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 1
    assert 'Unresolved Keeper references' in result.output
    assert 'keeper://UID1/field/host' in result.output
    assert '[hostName]' in result.output  # the part-selector hint
    assert not (app_dir / 'myapp' / '.env.dev').exists()


def test_env_respects_env_file_option(runner, app_dir, mock_keeper):
    (app_dir / 'tol-core' / 'config' / '.env.staging.template').write_text('CENTRAL=yes\n')
    (app_dir / 'myapp' / '.env.staging.template').write_text('APP=yes\n')
    result = runner.invoke(cli_module.cli, ['--env-file', '.env.staging', 'env'])
    assert result.exit_code == 0, result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.staging') == {
        'CENTRAL': 'yes',
        'APP': 'yes',
    }


def test_env_output_has_header_and_owner_only_permissions(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.template').write_text('APP=yes\n')
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    output = app_dir / 'myapp' / '.env.dev'
    assert output.read_text().startswith('# Generated by `tol env` from:')
    assert stat.S_IMODE(os.stat(output).st_mode) == 0o600


def test_env_warns_about_malformed_lines(runner, app_dir, mock_keeper):
    (app_dir / 'myapp' / '.env.dev.user').write_text(
        'base\nPOSTGRES_USER=quasar\n'
    )
    result = runner.invoke(cli_module.cli, ['env'])
    assert result.exit_code == 0, result.output
    assert 'skipping malformed line' in result.output
    assert read_env_vars(app_dir / 'myapp' / '.env.dev') == {'POSTGRES_USER': 'quasar'}


class TestGetFieldValue:
    """Field extraction against real keepercommander record objects."""

    @pytest.fixture
    def vault(self):
        return pytest.importorskip('keepercommander.vault')

    @pytest.fixture
    def typed_record(self, vault):
        record = vault.TypedRecord(version=3)
        record.record_uid = 'UID1'
        record.title = 'db-dev'
        record.fields.append(vault.TypedField.new_field('password', 'p@ss'))
        record.fields.append(
            vault.TypedField.new_field('host', {'hostName': 'db', 'port': '5432'})
        )
        record.custom.append(vault.TypedField.new_field('text', 'tok', 'API_TOKEN'))
        return record

    @pytest.fixture
    def legacy_record(self, vault):
        record = vault.PasswordRecord()
        record.record_uid = 'UID2'
        record.title = 'legacy'
        record.password = 'legacy-pass'
        record.custom.append(vault.CustomField.new_field('S3_KEY', 's3secret'))
        return record

    def test_typed_plain_field(self, typed_record):
        assert env_module.get_field_value(typed_record, 'field', 'password') == 'p@ss'

    def test_typed_custom_field_case_insensitive(self, typed_record):
        assert env_module.get_field_value(
            typed_record, 'custom_field', 'api_token') == 'tok'

    def test_typed_compound_field_parts(self, typed_record):
        assert env_module.get_field_value(typed_record, 'field', 'host', 'hostName') == 'db'
        assert env_module.get_field_value(typed_record, 'field', 'host', 'port') == '5432'

    def test_typed_compound_field_failures(self, typed_record):
        assert env_module.get_field_value(typed_record, 'field', 'host') is None
        assert env_module.get_field_value(typed_record, 'field', 'host', 'nope') is None
        assert env_module.get_field_value(typed_record, 'field', 'password', 'oops') is None

    def test_typed_missing_field(self, typed_record):
        assert env_module.get_field_value(typed_record, 'field', 'nothing') is None

    def test_legacy_fields(self, legacy_record):
        assert env_module.get_field_value(legacy_record, 'field', 'password') == 'legacy-pass'
        assert env_module.get_field_value(
            legacy_record, 'custom_field', 's3_key') == 's3secret'
        assert env_module.get_field_value(legacy_record, 'field', 'password', 'oops') is None
