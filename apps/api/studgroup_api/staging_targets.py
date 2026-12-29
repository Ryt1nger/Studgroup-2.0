"""Owner-approved staging resource identities; never infer a production target."""
from sqlalchemy.engine import URL

PROJECT = "zxttqitwlcuezkjjooyi"
PG_HOST = "aws-0-eu-central-1.pooler.supabase.com"
YDB_ENDPOINT = "grpcs://ydb.serverless.yandexcloud.net:2135"
YDB_DATABASE = "/ru-central1/b1g2j5aq3pottf0mtttp/etnk9km1h33j15087bv1"
YDB_KEY = "/etc/secrets/ydb-key.json"
PG_CA = "/etc/secrets/supabase-ca.crt"
PILOT_ORIGIN = "https://studgroup-2-staging.onrender.com"
PILOT_BOT = "stgp_bot"


def approved_postgres(url: URL) -> bool:
    return (
        url.host == PG_HOST and url.port == 5432
        and url.username == "postgres." + PROJECT and url.database == "postgres"
        and bool(url.password) and url.query.get("sslmode") == "verify-full"
    )
