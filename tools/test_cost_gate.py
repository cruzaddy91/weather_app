"""Edge cases for the cost gate. Run with: python3 tools/test_cost_gate.py"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cost_gate

NAT = "Resources:\n  Nat:\n    Type: AWS::EC2::NatGateway\n"


class GateCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "deploy/aws").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def approve(self, *lines: str):
        self.write("deploy/aws/cost-approved.txt", "\n".join(lines) + "\n")

    def run_gate(self):
        blocked, notes, _, _ = cost_gate.check(self.root)
        return blocked, notes


class StandingCharges(GateCase):
    def test_plain_resource_is_blocked(self):
        self.write("deploy/aws/t.yaml", NAT)
        blocked, _ = self.run_gate()
        self.assertEqual(len(blocked), 1)
        self.assertIn("deploy/aws/t.yaml:3 Nat (AWS::EC2::NatGateway)", blocked[0])

    def test_approved_resource_passes(self):
        self.write("deploy/aws/t.yaml", NAT)
        self.approve("deploy/aws/t.yaml Nat AWS::EC2::NatGateway  # needed")
        self.assertEqual(self.run_gate()[0], [])

    def test_approval_is_per_template_id_and_type(self):
        self.write("deploy/aws/a.yaml", NAT)
        self.write("deploy/aws/b.yaml", NAT)
        self.approve(
            "deploy/aws/a.yaml Nat AWS::EC2::NatGateway",
            "deploy/aws/b.yaml Nat AWS::KMS::Key",  # right id, wrong type
            "deploy/aws/b.yaml Other AWS::EC2::NatGateway",  # right type, wrong id
        )
        blocked, _ = self.run_gate()
        self.assertEqual(len(blocked), 1)
        self.assertIn("deploy/aws/b.yaml", blocked[0])

    def test_quoted_type_and_trailing_comment(self):
        for quoted in ("'AWS::KMS::Key'", '"AWS::KMS::Key"', "AWS::KMS::Key # the key"):
            self.write("deploy/aws/t.yaml", f"Resources:\n  K:\n    Type: {quoted}\n")
            self.assertEqual(len(self.run_gate()[0]), 1, quoted)

    def test_type_not_first_key(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  Db:\n    Condition: Prod\n    DeletionPolicy: Retain\n"
            "    Type: AWS::RDS::DBInstance\n",
        )
        blocked, _ = self.run_gate()
        self.assertIn(" Db (AWS::RDS::DBInstance)", blocked[0])

    def test_four_space_and_tab_indentation(self):
        self.write(
            "deploy/aws/a.yaml",
            "Resources:\n    Nat:\n        Type: AWS::EC2::NatGateway\n",
        )
        self.write(
            "deploy/aws/b.yaml", "Resources:\n\tNat:\n\t\tType: AWS::EC2::NatGateway\n"
        )
        self.assertEqual(len(self.run_gate()[0]), 2)

    def test_crlf_line_endings(self):
        self.write("deploy/aws/t.yaml", NAT.replace("\n", "\r\n"))
        self.assertEqual(len(self.run_gate()[0]), 1)

    def test_commented_out_resource_is_ignored(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  # Nat:\n  #   Type: AWS::EC2::NatGateway\n"
            "  B:\n    Type: AWS::S3::Bucket  # not AWS::EC2::NatGateway\n",
        )
        self.assertEqual(self.run_gate()[0], [])

    def test_similar_type_name_is_not_confused(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  A:\n    Type: AWS::KMS::Alias\n"
            "  P:\n    Type: AWS::RDS::DBClusterParameterGroup\n",
        )
        self.assertEqual(self.run_gate()[0], [])

    def test_parameter_types_are_not_resources(self):
        self.write(
            "deploy/aws/t.yaml",
            "Parameters:\n  Key:\n    Type: AWS::EC2::KeyPair::KeyName\n"
            "Resources:\n  B:\n    Type: AWS::S3::Bucket\n",
        )
        self.assertEqual(self.run_gate()[0], [])

    def test_flow_style_fails_closed(self):
        self.write(
            "deploy/aws/t.yaml", "Resources:\n  Nat: {Type: AWS::EC2::NatGateway}\n"
        )
        blocked, _ = self.run_gate()
        self.assertEqual(len(blocked), 1)
        self.assertIn("* (AWS::EC2::NatGateway)", blocked[0])
        self.approve("deploy/aws/t.yaml * AWS::EC2::NatGateway")
        self.assertEqual(self.run_gate()[0], [])

    def test_two_of_a_kind_need_two_approvals(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  K1:\n    Type: AWS::KMS::Key\n  K2:\n    Type: AWS::KMS::Key\n",
        )
        self.approve("deploy/aws/t.yaml K1 AWS::KMS::Key")
        blocked, _ = self.run_gate()
        self.assertEqual(len(blocked), 1)
        self.assertIn(" K2 ", blocked[0])

    def test_json_template(self):
        self.write(
            "deploy/aws/t.json",
            '{"AWSTemplateFormatVersion": "2010-09-09", "Resources": '
            '{"Nat": {"Type": "AWS::EC2::NatGateway"}, "B": {"Type": "AWS::S3::Bucket"}}}',
        )
        blocked, _ = self.run_gate()
        self.assertEqual(len(blocked), 1)
        self.assertIn("Nat (AWS::EC2::NatGateway)", blocked[0])

    def test_broken_json_is_blocked_not_passed(self):
        self.write(
            "deploy/aws/t.json",
            '{"Resources": {"Nat": {"Type": "AWS::EC2::NatGateway"}',
        )
        blocked, _ = self.run_gate()
        self.assertIn("not valid JSON", blocked[0])

    def test_template_in_a_subfolder_is_found(self):
        self.write("deploy/aws/nested/deep/t.yml", NAT)
        self.assertEqual(len(self.run_gate()[0]), 1)

    def test_non_template_yaml_is_ignored(self):
        self.write("deploy/compose.yaml", "services:\n  web:\n    image: nginx\n")
        blocked, _, n_templates, _ = cost_gate.check(self.root)
        self.assertEqual((blocked, n_templates), ([], 0))

    def test_no_deploy_folder_passes(self):
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(cost_gate.check(Path(empty))[0], [])

    def test_stale_approval_is_a_note_not_a_block(self):
        self.write("deploy/aws/t.yaml", "Resources:\n  B:\n    Type: AWS::S3::Bucket\n")
        self.approve("deploy/aws/t.yaml Gone AWS::KMS::Key")
        blocked, notes = self.run_gate()
        self.assertEqual(blocked, [])
        self.assertEqual(len(notes), 1)

    def test_malformed_approval_lines_approve_nothing(self):
        self.write("deploy/aws/t.yaml", NAT)
        self.approve(
            "Nat",
            "deploy/aws/t.yaml Nat",
            "# deploy/aws/t.yaml Nat AWS::EC2::NatGateway",
            "",
        )
        self.assertEqual(len(self.run_gate()[0]), 1)


class Logs(GateCase):
    def test_log_group_without_retention_is_blocked(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  L:\n    Type: AWS::Logs::LogGroup\n    Properties:\n      LogGroupName: /x\n",
        )
        self.assertIn("no RetentionInDays", self.run_gate()[0][0])

    def test_retention_only_in_a_comment_does_not_count(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  L:\n    Type: AWS::Logs::LogGroup\n    Properties:\n"
            "      LogGroupName: /x  # RetentionInDays: 14 later\n      # RetentionInDays: 14\n",
        )
        self.assertEqual(len(self.run_gate()[0]), 1)

    def test_retention_by_reference_passes(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  L:\n    Type: AWS::Logs::LogGroup\n    Properties:\n"
            "      RetentionInDays: !Ref Days\n",
        )
        self.assertEqual(self.run_gate()[0], [])

    def test_retention_on_a_neighbor_does_not_leak(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  Bad:\n    Type: AWS::Logs::LogGroup\n"
            "  Good:\n    Type: AWS::Logs::LogGroup\n    Properties:\n      RetentionInDays: 7\n",
        )
        blocked, _ = self.run_gate()
        self.assertEqual(len(blocked), 1)
        self.assertIn(" Bad ", blocked[0])

    def test_function_without_a_log_group_is_blocked(self):
        self.write(
            "deploy/aws/t.yaml", "Resources:\n  Fn:\n    Type: AWS::Lambda::Function\n"
        )
        self.assertIn("automatic group that never expires", self.run_gate()[0][0])

    def test_function_with_logging_config_passes(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  Fn:\n    Type: AWS::Lambda::Function\n    Properties:\n"
            "      LoggingConfig: {LogGroup: !Ref L}\n"
            "  L:\n    Type: AWS::Logs::LogGroup\n    Properties:\n      RetentionInDays: 14\n",
        )
        self.assertEqual(self.run_gate()[0], [])

    def test_function_with_named_default_group_passes(self):
        self.write(
            "deploy/aws/t.yaml",
            "Resources:\n  Fn:\n    Type: AWS::Lambda::Function\n"
            "  L:\n    Type: AWS::Logs::LogGroup\n    Properties:\n"
            "      LogGroupName: !Sub /aws/lambda/${Fn}\n      RetentionInDays: 14\n",
        )
        self.assertEqual(self.run_gate()[0], [])


class CommandLine(GateCase):
    def test_exit_codes(self):
        self.write("deploy/aws/t.yaml", NAT)
        root = ["--root", str(self.root)]
        self.assertEqual(cost_gate.main(root), 1)
        self.approve("deploy/aws/t.yaml Nat AWS::EC2::NatGateway")
        self.assertEqual(cost_gate.main(root), 0)

    def test_missing_named_template_is_an_error_not_a_pass(self):
        self.assertEqual(
            cost_gate.main(["--root", str(self.root), "deploy/aws/nope.yaml"]), 2
        )

    def test_non_utf8_bytes_do_not_crash(self):
        (self.root / "deploy/aws/t.yaml").write_bytes(NAT.encode() + b"  # caf\xe9\n")
        self.assertEqual(len(self.run_gate()[0]), 1)

    def test_this_repo_passes(self):
        blocked, _, n_templates, _ = cost_gate.check(cost_gate.ROOT)
        self.assertEqual(blocked, [])
        self.assertGreater(n_templates, 0)


if __name__ == "__main__":
    unittest.main()
