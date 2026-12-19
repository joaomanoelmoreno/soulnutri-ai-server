"""Read-only preflight for the existing iOS staging service."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

SERVICE = "soulnutri-staging-v2"
STATUS_URL = f"https://{SERVICE}.onrender.com/api/ios-homologacao/status"
CONTRACT = "cibi_identity_v1"
DATABASE = "soulnutri_staging"
MAX_STATUS_BYTES = 16_384


class Blocked(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        raise Blocked("stage status redirected")


def digest(path):
    with path.open("rb") as stream:
        result = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def unique_fields(pairs):
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise Blocked("duplicate field in staging metadata")
        fields[key] = value
    return fields


def validate_recovery(plan, target_sha, artifact):
    if not re.fullmatch(r"[0-9a-f]{40}", target_sha) or plan.get("source_sha") != target_sha:
        raise Blocked("recovery plan does not bind the exact source commit")
    if plan.get("service") != SERVICE or plan.get("database") != DATABASE:
        raise Blocked("recovery plan targets a different service or database")
    if plan.get("method") != "redeploy_verified_artifact" or plan.get("configuration") != "current":
        raise Blocked("recovery must use the verified artifact and the current staging configuration")
    expected = plan.get("artifact_sha256")
    if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise Blocked("recovery plan lacks an artifact SHA-256")
    if digest(artifact) != expected:
        raise Blocked("recovery artifact differs from the reviewed artifact")


def validate_status(status, *, instance, index_id, index_sha):
    if (not re.fullmatch(r"[0-9a-f]{32}", instance)
            or not re.fullmatch(r"[0-9a-f]{64}", index_sha) or not index_id):
        raise Blocked("an expected staging instance and index must be supplied")
    expected = {
        "environment": "ios_homologacao",
        "instance_id": instance,
        "identity_contract": CONTRACT,
        "index_id": index_id,
        "index_sha256": index_sha,
        "database": DATABASE,
        "external_providers": "disabled",
        "staging_db_challenge": "verified",
    }
    if status != expected:
        raise Blocked("staging runtime identity does not match the expected instance and index")


def read_status():
    request = Request(STATUS_URL, headers={"Accept": "application/json"})
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=8) as response:
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            raise Blocked("expected HTTP 200 with a JSON staging status")
        body = response.read(MAX_STATUS_BYTES + 1)
    if len(body) > MAX_STATUS_BYTES:
        raise Blocked("staging response exceeds the permitted size")
    return json.loads(body, object_pairs_hook=unique_fields)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    checks = parser.add_subparsers(dest="check", required=True)
    probe = checks.add_parser("probe")
    probe.add_argument("--instance", required=True)
    probe.add_argument("--index-id", required=True)
    probe.add_argument("--index-sha", required=True)
    recovery = checks.add_parser("recovery")
    recovery.add_argument("--plan", required=True, type=Path)
    recovery.add_argument("--source-sha", required=True)
    recovery.add_argument("--artifact", required=True, type=Path)
    args = parser.parse_args()
    try:
        if args.check == "probe":
            validate_status(read_status(), instance=args.instance, index_id=args.index_id, index_sha=args.index_sha)
        else:
            plan = json.loads(args.plan.read_bytes(), object_pairs_hook=unique_fields)
            if not isinstance(plan, dict):
                raise Blocked("recovery plan must be a JSON object")
            validate_recovery(plan, args.source_sha, args.artifact)
    except Blocked as error:
        parser.exit(1, f"Blocked: {error}\n")
    except (OSError, URLError, ValueError):
        parser.exit(1, "Blocked: could not read valid staging evidence\n")
    print("Preflight passed. Independent review and administrative authorization remain required.")


if __name__ == "__main__":
    main()
