"""BI 전용 읽기 계정 (Phase 5-2).

왜 따로 계정을 두나요?
    Tableau용 CSV 내보내기(ops/tableau_export.py)는 mart만 읽으면 됩니다. 파이프라인 계정(future_stress)을 쓰면
    그 비밀번호로 raw · silver · gold를 지우거나 바꿀 수 있습니다. mart 스키마에 SELECT 권한만 있는 계정을
    따로 만들어, 내보내기(나중에 Tableau Desktop이 직접 붙더라도) 쪽에서 무엇을 해도 표를 바꿀 수 없게 합니다.
    (Streamlit 대시보드는 읽기 전용 트랜잭션으로 막았지만 같은 계정이라 풀 수 있었습니다. docs/notes/19)

dbt가 표를 다시 만들 때 권한이 사라지지 않나요?
    dbt는 매번 새 표를 만들어 이름을 바꿔 끼웁니다. 그래서 '이미 있는 표'에 준 권한만으로는 다음 build 때 사라집니다.
    ALTER DEFAULT PRIVILEGES로 '앞으로 파이프라인 계정이 이 스키마에 만드는 표'에도 SELECT가 붙게 해 둡니다.

실행 (저장소 루트에서, docker compose up -d 뒤 한 번. 다시 실행해도 같은 결과)
    .venv\\Scripts\\python -m future_stress.storage.local_env  ← .env에 BI_READER_USER · BI_READER_PASSWORD가 없으면 먼저
    .venv\\Scripts\\python -m future_stress.storage.bi_reader
"""

import argparse

import psycopg
from psycopg import sql

from ..io_utils import read_env_value
from .warehouse import Warehouse

# 원본 mart와 합성 mart (README 캡처는 합성으로 찍음)
BI_SCHEMAS = ["mart", "synthetic_mart"]


def setup_statements(reader, password, owner, database, schemas):
    """읽기 계정을 만들고 권한을 주는 SQL 목록. 몇 번을 실행해도 결과가 같게 (없으면 만들고, 있으면 비밀번호만 맞춤)."""
    role = sql.Identifier(reader)
    statements = [
        # 계정이 없을 때만 만듦. CREATE ROLE에는 IF NOT EXISTS가 없어 DO 블록으로 확인
        sql.SQL("DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = {name}) THEN "
                "CREATE ROLE {role}; END IF; END $$").format(name=sql.Literal(reader), role=role),
        # 로그인만 되고 다른 권한은 없게. 비밀번호는 .env의 값으로 맞춤 (바꾸면 다시 실행)
        sql.SQL("ALTER ROLE {role} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {password}")
        .format(role=role, password=sql.Literal(password)),
        sql.SQL("GRANT CONNECT ON DATABASE {database} TO {role}").format(database=sql.Identifier(database), role=role),
    ]
    for schema in schemas:
        name = sql.Identifier(schema)
        statements += [
            # dbt build 전이라도 권한을 걸 수 있게 스키마를 먼저 만들어 둠 (dbt도 없으면 만듦)
            sql.SQL("CREATE SCHEMA IF NOT EXISTS {schema}").format(schema=name),
            sql.SQL("GRANT USAGE ON SCHEMA {schema} TO {role}").format(schema=name, role=role),
            # 지금 있는 표
            sql.SQL("GRANT SELECT ON ALL TABLES IN SCHEMA {schema} TO {role}").format(schema=name, role=role),
            # 앞으로 파이프라인 계정이 만드는 표 (dbt가 다시 만드는 표)
            sql.SQL("ALTER DEFAULT PRIVILEGES FOR ROLE {owner} IN SCHEMA {schema} GRANT SELECT ON TABLES TO {role}")
            .format(owner=sql.Identifier(owner), schema=name, role=role),
        ]
    return statements


def setup_bi_reader(warehouse, reader, password, schemas=BI_SCHEMAS):
    """파이프라인 계정으로 접속해 읽기 계정을 만들고 권한을 줍니다. 한 트랜잭션이라 중간에 실패하면 모두 되돌립니다."""
    with warehouse.connect() as connection:
        owner, database = connection.execute("SELECT current_user, current_database()").fetchone()
        for statement in setup_statements(reader, password, owner, database, schemas):
            connection.execute(statement)
    return owner


def main():
    argparse.ArgumentParser(description="BI 읽기 계정 만들기 (mart 스키마 SELECT만)").parse_args()
    try:
        reader = read_env_value("BI_READER_USER")
        password = read_env_value("BI_READER_PASSWORD")
    except ValueError:
        reader = None
    if not reader:
        raise SystemExit("[중단] .env에 BI_READER_USER · BI_READER_PASSWORD가 없습니다. "
                         "'python -m future_stress.storage.local_env'를 먼저 실행해 주세요.")
    try:
        owner = setup_bi_reader(Warehouse.from_environment(), reader, password)
    except psycopg.OperationalError:
        raise SystemExit("[중단] PostgreSQL에 연결할 수 없습니다. 'docker compose up -d'로 띄운 뒤 다시 실행해 주세요.") from None
    print(f"읽기 계정 '{reader}': {', '.join(BI_SCHEMAS)} 스키마 SELECT만 (표 주인 {owner}). 비밀번호는 .env에 있습니다.")


if __name__ == "__main__":
    main()
