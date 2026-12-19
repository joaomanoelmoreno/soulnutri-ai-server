import hashlib
from email.message import Message
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

import preflight


class StagingPreflightTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.artifact = Path(self.temporary.name) / "artifact"
        self.artifact.write_bytes(b"synthetic release")
        self.commit = "a" * 40
        self.plan = {
            "service": preflight.SERVICE,
            "database": preflight.DATABASE,
            "source_sha": self.commit,
            "artifact_sha256": hashlib.sha256(self.artifact.read_bytes()).hexdigest(),
            "method": "redeploy_verified_artifact",
            "configuration": "current",
        }
        self.expected = {"instance": "b" * 32, "index_id": "synthetic-index", "index_sha": "c" * 64}
        self.status = {
            "environment": "ios_homologacao",
            "instance_id": self.expected["instance"],
            "identity_contract": preflight.CONTRACT,
            "index_id": self.expected["index_id"],
            "index_sha256": self.expected["index_sha"],
            "database": preflight.DATABASE,
            "external_providers": "disabled",
            "staging_db_challenge": "verified",
        }

    def test_exact_source_and_artifact(self):
        preflight.validate_recovery(self.plan, self.commit, self.artifact)

    def test_unreviewed_source_or_changed_artifact(self):
        with self.assertRaisesRegex(preflight.Blocked, "exact source commit"):
            preflight.validate_recovery(self.plan, "d" * 40, self.artifact)
        self.artifact.write_bytes(b"changed")
        with self.assertRaisesRegex(preflight.Blocked, "reviewed artifact"):
            preflight.validate_recovery(self.plan, self.commit, self.artifact)

    def test_legacy_rollback_or_historic_configuration(self):
        for overrides in ({"method": "provider_rollback"}, {"configuration": "historical"}):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(preflight.Blocked, "current staging"):
                preflight.validate_recovery(self.plan | overrides, self.commit, self.artifact)

    def test_other_service_and_database(self):
        for overrides in ({"service": "production"}, {"database": "soulnutri"}):
            with self.subTest(overrides=overrides), self.assertRaisesRegex(preflight.Blocked, "different service or database"):
                preflight.validate_recovery(self.plan | overrides, self.commit, self.artifact)

    def test_runtime_contract_and_isolation(self):
        preflight.validate_status(self.status, **self.expected)
        for mismatch in ({"database": "soulnutri"}, {"identity_contract": ""}, {"external_providers": "enabled"},
                         {"instance_id": "d" * 32}, {"index_sha256": "d" * 64}, {"staging_db_challenge": "missing"}):
            with self.subTest(mismatch=mismatch), self.assertRaisesRegex(preflight.Blocked, "runtime identity"):
                preflight.validate_status(self.status | mismatch, **self.expected)

    @patch("preflight.build_opener")
    def test_probe_rejects_legacy_html_and_duplicate_fields(self, opener):
        response = MagicMock()
        response.status = 200
        response.headers = Message()
        response.headers["Content-Type"] = "text/html"
        opener.return_value.open.return_value.__enter__.return_value = response
        with self.assertRaisesRegex(preflight.Blocked, "JSON staging status"):
            preflight.read_status()
        response.headers.replace_header("Content-Type", "application/json")
        response.read.return_value = b'{"database":"soulnutri","database":"soulnutri_staging"}'
        with self.assertRaisesRegex(preflight.Blocked, "duplicate field"):
            preflight.read_status()
        response.read.return_value = json.dumps(self.status).encode()
        self.assertEqual(preflight.read_status(), self.status)
        self.assertEqual(opener.return_value.open.call_args.args[0].full_url, preflight.STATUS_URL)

    def test_probe_rejects_redirect(self):
        with self.assertRaisesRegex(preflight.Blocked, "redirected"):
            preflight.NoRedirect().redirect_request()


if __name__ == "__main__":
    unittest.main()
