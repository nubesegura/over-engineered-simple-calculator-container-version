#!/usr/bin/env python3
"""Write the first value of the application secret on the Terraform path, only when it has no AWSCURRENT version.

    python aws/scripts/secret_seed.py --secret-id NAME --db-host HOST --db-port PORT --db-name NAME [--profile P]

The connection data are the outputs of the database unit. The password comes from Secrets Manager; the value goes
in the request body only and is never an argument, a file or output. With a current value nothing is written, so a
rotated password is never overwritten. Exit codes: 0 written or already set, 1 error, 2 wrong arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
import uuid
from collections.abc import Sequence
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from iac_common import (
    ClientFactory,
    Emit,
    ScriptError,
    aws_error,
    error_code,
    make_client_factory,
    print_line,
)

PASSWORD_LENGTH = 32


def describe(client: Any, secret_id: str) -> dict[str, Any]:
    """The description of the secret (never its value); refuses one that is scheduled for deletion."""
    secret: dict[str, Any] = client.describe_secret(SecretId=secret_id)
    if secret.get("DeletedDate"):
        raise ScriptError("the secret is scheduled for deletion; restore it first")
    return secret


def has_current_value(secret: dict[str, Any]) -> bool:
    """True when a version holds AWSCURRENT."""
    versions = secret.get("VersionIdsToStages") or {}
    return any("AWSCURRENT" in stages for stages in versions.values())


def seed(client: Any, secret_id: str, connection: dict[str, Any], emit: Emit) -> None:
    """Write `connection` plus a new password, unless the secret already has a current value."""
    if has_current_value(describe(client, secret_id)):
        emit("The secret already has a current value; nothing written.")
        return
    password = client.get_random_password(PasswordLength=PASSWORD_LENGTH, ExcludePunctuation=True)
    value = json.dumps({**connection, "password": password["RandomPassword"]})
    # Checked again right before the write.
    secret = describe(client, secret_id)
    if has_current_value(secret):
        emit("The secret got a current value meanwhile; nothing written.")
        return
    # One token per secret: a concurrent run with another password is rejected. It comes from the ARN, whose
    # suffix differs when a secret is deleted and created again with the same name.
    token = str(uuid.uuid5(uuid.NAMESPACE_URL, f"first-value:{secret['ARN']}"))
    try:
        client.put_secret_value(SecretId=secret_id, SecretString=value, ClientRequestToken=token)
    except ClientError as exc:
        if error_code(exc) != "ResourceExistsException" or not has_current_value(describe(client, secret_id)):
            raise
        emit("The secret got a current value meanwhile; nothing written.")
        return
    emit("First value written to the secret.")


def main(argv: Sequence[str] | None = None, factory: ClientFactory | None = None, emit: Emit = print_line) -> int:
    parser = argparse.ArgumentParser(description="Write the first value of the application secret.")
    parser.add_argument("--secret-id", required=True)
    parser.add_argument("--db-host", required=True)
    parser.add_argument("--db-port", required=True, type=int)
    parser.add_argument("--db-name", required=True)
    parser.add_argument("--username", default="calc_app")
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--profile")
    args = parser.parse_args(argv)
    if not args.secret_id.strip() or not args.db_host.strip() or not args.db_name.strip():
        parser.error("--secret-id, --db-host and --db-name must not be empty")
    # The keys of the CloudFormation secret, which the rotation function and the migration read.
    connection = {
        "dbname": args.db_name,
        "engine": "postgres",
        "host": args.db_host,
        "port": args.db_port,
        "username": args.username,
    }
    try:
        client = (factory or make_client_factory(args.profile))("secretsmanager", args.region)
        seed(client, args.secret_id, connection, emit)
    except ScriptError as exc:
        emit(f"::error::{exc}.")
        return 1
    except ClientError as exc:
        emit(f"::error::Secrets Manager call failed ({aws_error(exc)} in {exc.operation_name}).")
        return 1
    except BotoCoreError as exc:
        emit(f"::error::Secrets Manager call failed ({aws_error(exc)}).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
