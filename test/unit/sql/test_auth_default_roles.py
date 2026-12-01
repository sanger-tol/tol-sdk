# SPDX-FileCopyrightText: 2026 Genome Research Ltd.
#
# SPDX-License-Identifier: MIT

from types import SimpleNamespace
from unittest.mock import Mock

from flask import Flask

import pytest

import requests

import responses

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from tol.api_base.auth import OidcConfig
from tol.sources.quasar import quasar
from tol.sql import model_base
from tol.sql.auth import db_auth_blueprint


@pytest.fixture
def auth(tmp_path, monkeypatch):
    base = model_base()
    datasource = Mock()
    datasource.get_one.return_value = SimpleNamespace(default_roles={
        r'.+@sanger\.ac\.uk': ['sanger', 'read-only'],
        r'alice@.+': ['read-only'],
    })
    monkeypatch.setattr('tol.sql.auth.blueprint.quasar', lambda: datasource)

    db_uri = f'sqlite:///{tmp_path / "auth.db"}'
    config = OidcConfig('', 'https://id.example/userinfo', '', '', '', '', '')
    blueprint = db_auth_blueprint(
        base,
        db_uri,
        oidc_config_factory=lambda: config,
        oidc_id_target='sub',
        web_app_id='app',
    )
    engine = create_engine(db_uri)
    base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as session:
        session.add_all([
            blueprint.models.role_class(name='sanger'),
            blueprint.models.role_class(name='read-only'),
        ])

    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(blueprint)
    blueprint.register_authenticator(app)
    return app.test_client(), sessions, blueprint.models, datasource


def profile(client, email, verified=True, subject='subject-1'):
    with responses.RequestsMock() as mocked:
        mocked.get(
            'https://id.example/userinfo',
            json={'sub': subject, 'email': email, 'email_verified': verified},
        )
        return client.post('/auth/profile', json={'token': f'token-{subject}'})


def test_new_user_receives_matching_roles_once(auth):
    client, sessions, models, datasource = auth
    assert profile(client, 'alice@sanger.ac.uk').status_code == 200
    datasource.get_one.assert_called_once_with('web_app', 'app')
    response = client.get('/auth/roles', headers={'token': 'token-subject-1'})
    assert response.json['roles'] == ['read-only', 'sanger']
    with sessions.begin() as session:
        user = session.query(models.user_class).one()
        assert user.oidc_id == 'subject-1'
        assert user.role_names == ['read-only', 'sanger']
        binding = session.query(models.role_binding_class).join(
            models.role_class
        ).filter_by(name='sanger').one()
        session.delete(binding)

    assert profile(client, 'alice@sanger.ac.uk').status_code == 200
    datasource.get_one.assert_called_once()
    with sessions() as session:
        assert session.query(models.user_class).one().role_names == ['read-only']


def test_unmatched_email_does_not_get_roles(auth):
    client, sessions, models, _ = auth
    assert profile(client, 'bob@sanger.ac.uk.attacker.example', verified=False).status_code == 200
    with sessions() as session:
        assert session.query(models.user_class).one().role_names == []


def test_missing_email_rolls_back_new_user(auth):
    client, sessions, models, _ = auth
    with pytest.raises(ValueError, match='email is required'):
        profile(client, None)
    with sessions() as session:
        assert session.query(models.user_class).count() == 0


@pytest.mark.parametrize('verified', [False, None, 'true'])
def test_matching_rule_requires_verified_email(auth, verified):
    client, sessions, models, _ = auth
    response = profile(client, 'alice@sanger.ac.uk', verified=verified)
    assert response.status_code == 403
    with sessions() as session:
        assert session.query(models.user_class).count() == 0
        assert session.query(models.role_binding_class).count() == 0
        assert session.query(models.token_class).count() == 0
    assert profile(client, 'alice@sanger.ac.uk', verified=True).status_code == 200


@pytest.mark.parametrize('rules', [
    {r'.+@sanger\.ac\.uk': ['unknown']},
    {'[': ['sanger']},
    {r'.+@sanger\.ac\.uk': 'sanger'},
])
def test_invalid_configuration_rolls_back_new_user(auth, rules):
    client, sessions, models, datasource = auth
    datasource.get_one.return_value.default_roles = rules
    with pytest.raises(ValueError):
        profile(client, 'alice@sanger.ac.uk')
    with sessions() as session:
        assert session.query(models.user_class).count() == 0
        assert session.query(models.role_binding_class).count() == 0


def test_missing_web_app_rolls_back_new_user(auth):
    client, sessions, models, datasource = auth
    datasource.get_one.return_value = None
    with pytest.raises(ValueError, match='not found'):
        profile(client, 'alice@sanger.ac.uk')
    with sessions() as session:
        assert session.query(models.user_class).count() == 0


def test_get_or_create_reports_whether_user_was_created(auth):
    _, sessions, models, _ = auth
    with sessions() as session:
        user, created = models.user_class.get_or_create(session, 'subject')
        assert created is True
        same_user, created = models.user_class.get_or_create(session, 'subject')
        assert created is False
        assert same_user.id == user.id


def test_web_app_id_must_not_be_empty(tmp_path):
    with pytest.raises(ValueError, match='must not be empty'):
        db_auth_blueprint(
            model_base(),
            f'sqlite:///{tmp_path / "auth.db"}',
            oidc_config_factory=lambda: OidcConfig('', '', '', '', '', '', ''),
            web_app_id='',
        )


def test_quasar_failure_rolls_back_new_user(auth):
    client, sessions, models, datasource = auth
    datasource.get_one.side_effect = requests.ConnectionError('Quasar unavailable')
    with pytest.raises(requests.ConnectionError, match='Quasar unavailable'):
        profile(client, 'alice@sanger.ac.uk')
    with sessions() as session:
        assert session.query(models.user_class).count() == 0
        assert session.query(models.role_binding_class).count() == 0


@responses.activate
def test_fetches_web_app_from_quasar_api_without_local_table(auth, monkeypatch):
    client, sessions, models, _ = auth
    monkeypatch.setattr('tol.sql.auth.blueprint.quasar', quasar)
    monkeypatch.setenv('QUASAR_URL', 'https://quasar.example')
    monkeypatch.setenv('QUASAR_API_PATH', '/api')
    monkeypatch.setenv('QUASAR_API_DATA_PATH', '/data')
    monkeypatch.setenv('QUASAR_DATASPACE', 'core')
    monkeypatch.setenv('QUASAR_API_KEY', 'service-token')
    base_url = 'https://quasar.example/api/data/core'
    responses.get(
        'https://id.example/userinfo',
        json={'sub': 'subject-1', 'email': 'alice@sanger.ac.uk', 'email_verified': True},
    )
    responses.get(
        f'{base_url}/_config/attribute_types',
        json={'web_app': {'default_roles': 'dict'}},
    )
    responses.get(
        f'{base_url}/_config/operations',
        json={'web_app': {'noauth': ['detailGet']}},
    )
    responses.get(f'{base_url}/_config/relationships', json={})
    responses.get(
        f'{base_url}/web_app/app',
        json={'data': {
            'type': 'web_app',
            'id': 'app',
            'attributes': {'default_roles': {r'.+@sanger\.ac\.uk': ['sanger']}},
        }},
    )

    assert client.post('/auth/profile', json={'token': 'token'}).status_code == 200
    app_request = next(
        call.request for call in responses.calls if call.request.url == f'{base_url}/web_app/app'
    )
    assert app_request.headers['token'] == 'service-token'
    with sessions() as session:
        assert 'web_app' not in inspect(session.get_bind()).get_table_names()
        assert session.query(models.user_class).one().role_names == ['sanger']

    responses.replace(
        responses.GET,
        'https://id.example/userinfo',
        json={'sub': 'subject-2', 'email': 'alice@sanger.ac.uk', 'email_verified': True},
    )
    responses.replace(responses.GET, f'{base_url}/web_app/app', status=404)
    with pytest.raises(ValueError, match='not found in Quasar'):
        client.post('/auth/profile', json={'token': 'another-token'})
    with sessions() as session:
        assert session.query(models.user_class).count() == 1
