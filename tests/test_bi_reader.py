"""BI 읽기 계정: mart만 읽고, 다른 스키마는 못 읽고, 아무것도 바꾸지 못하는지."""

import secrets

import psycopg
import pytest

from future_stress.storage import local_env
from future_stress.storage.bi_reader import setup_bi_reader, setup_statements
from future_stress.storage.warehouse import Warehouse


def test_statements_cover_every_schema_once():
    statements = setup_statements("bi_reader", "pw", "owner", "db", ["mart", "synthetic_mart"])
    assert len(statements) == 3 + 4 * 2       # 계정 · 로그인 · 접속 + 스키마마다 (만들기 · 사용 · 지금 표 · 앞으로 표)


def test_local_env_adds_reader_account_without_touching_existing(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("POSTGRES_PASSWORD=keep\n", encoding="utf-8")
    written = local_env.init_env(env_file)
    assert {"BI_READER_USER", "BI_READER_PASSWORD"} <= set(written)
    assert "POSTGRES_PASSWORD" not in written and "POSTGRES_PASSWORD=keep" in env_file.read_text(encoding="utf-8")


@pytest.fixture
def owner_and_names():
    """임시 계정 · 스키마 이름으로 확인하고 끝나면 지웁니다 (실제 bi_reader · mart는 건드리지 않음)."""
    try:
        owner = Warehouse.from_environment()
        with owner.connect():
            pass
    except Exception as error:  # noqa: BLE001
        pytest.skip(f"PostgreSQL에 연결할 수 없음: {type(error).__name__}")
    suffix = secrets.token_hex(4)
    names = {"reader": f"bi_reader_test_{suffix}", "password": secrets.token_urlsafe(16),
             "mart": f"mart_test_{suffix}", "gold": f"gold_test_{suffix}"}
    yield owner, names
    with owner.connect() as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {names['mart']} CASCADE")
        connection.execute(f"DROP SCHEMA IF EXISTS {names['gold']} CASCADE")
        connection.execute(f"DROP OWNED BY {names['reader']}")    # 계정에 준 권한 · 기본 권한까지 지움
        connection.execute(f"DROP ROLE IF EXISTS {names['reader']}")


@pytest.mark.integration
def test_reader_sees_only_mart_and_cannot_change_anything(owner_and_names):
    owner, names = owner_and_names
    mart, gold = names["mart"], names["gold"]
    with owner.connect() as connection:
        connection.execute(f"CREATE SCHEMA {mart}")
        connection.execute(f"CREATE SCHEMA {gold}")
        connection.execute(f"CREATE TABLE {mart}.before_setup AS SELECT 1 AS value")
        connection.execute(f"CREATE TABLE {gold}.hidden AS SELECT 1 AS value")

    setup_bi_reader(owner, names["reader"], names["password"], [mart])
    setup_bi_reader(owner, names["reader"], names["password"], [mart])    # 두 번 실행해도 됨

    with owner.connect() as connection:                                     # dbt가 표를 다시 만드는 것과 같은 상황
        connection.execute(f"CREATE TABLE {mart}.after_setup AS SELECT 2 AS value")

    reader = Warehouse.from_environment(user=names["reader"], password=names["password"])

    def run(query):
        with reader.connect() as connection:
            return connection.execute(query).fetchall()

    assert run(f"SELECT value FROM {mart}.before_setup") == [(1,)]
    assert run(f"SELECT value FROM {mart}.after_setup") == [(2,)]         # 나중에 만든 표도 읽힘
    for forbidden in (f"SELECT * FROM {gold}.hidden",                     # mart 밖은 못 읽음
                      f"INSERT INTO {mart}.before_setup VALUES (3)",      # 바꾸지 못함
                      f"DROP TABLE {mart}.before_setup",
                      f"CREATE TABLE {mart}.new_table (value int)"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            run(forbidden)
