#!/usr/bin/env python3
"""Cost gate for CloudFormation templates.

Blocks a template that adds a resource with a standing charge (billed by the
hour or month whether or not anything uses it) until that resource is listed in
the approved file. Also blocks a log group with no retention period, because
logs kept forever are a bill that only grows.

It fails closed. A standing-charge type that appears in a template in a form
the parser cannot tie to a resource (flow style, an odd layout) is blocked
too, and a template that cannot be read is an error, never a pass.

Standard library only, so the commit hook and CI can both run it with any
python3 and no virtual environment. Paths are relative to the repo root, so it
gives the same answer from any working directory.

Usage:
    cost_gate.py                         # every template under deploy/
    cost_gate.py path/to/template.yaml   # named templates only
    cost_gate.py --approved FILE ...     # default: deploy/aws/cost-approved.txt

Approved file: one resource per line, "<template path> <LogicalId> <Type>",
with the reason after a "#". Tests: tools/test_cost_gate.py.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# Resource types that bill for existing, not for use. Prices are rough
# us-east-1 list prices, shown only so the size of the decision is visible.
STANDING_CHARGE = {
    "AWS::EC2::NatGateway": "about $33 a month plus data processing",
    "AWS::EC2::Instance": "billed hourly while running; size sets the price",
    "AWS::EC2::EIP": "about $3.65 a month per public IPv4 address",
    "AWS::EC2::VPCEndpoint": "interface endpoints are about $7.30 a month per zone (gateway endpoints are free)",
    "AWS::EC2::TransitGateway": "about $36 a month per attachment",
    "AWS::EC2::VPNConnection": "about $36 a month",
    "AWS::ElasticLoadBalancingV2::LoadBalancer": "about $16 a month plus capacity units",
    "AWS::ElasticLoadBalancing::LoadBalancer": "about $18 a month plus data",
    "AWS::RDS::DBInstance": "billed hourly; smallest is about $12 a month plus storage",
    "AWS::RDS::DBCluster": "billed hourly per instance or capacity unit",
    "AWS::RDS::DBProxy": "billed hourly per vCPU of the database behind it",
    "AWS::ElastiCache::CacheCluster": "billed hourly; smallest is about $12 a month",
    "AWS::ElastiCache::ReplicationGroup": "billed hourly per node",
    "AWS::ElastiCache::ServerlessCache": "minimum charge of about $90 a month",
    "AWS::OpenSearchService::Domain": "billed hourly; smallest is about $26 a month",
    "AWS::OpenSearchServerless::Collection": "minimum of about $350 a month",
    "AWS::Redshift::Cluster": "billed hourly; smallest is about $180 a month",
    "AWS::MSK::Cluster": "billed hourly per broker",
    "AWS::Kinesis::Stream": "about $11 a month per provisioned shard",
    "AWS::EKS::Cluster": "about $73 a month for the control plane",
    "AWS::ECS::Service": "Fargate tasks bill per second while the service runs",
    "AWS::AppRunner::Service": "billed for provisioned memory even when idle",
    "AWS::SageMaker::Endpoint": "billed hourly while the endpoint exists",
    "AWS::SageMaker::NotebookInstance": "billed hourly while running",
    "AWS::Transfer::Server": "about $216 a month per protocol",
    "AWS::KMS::Key": "$1 a month per key, plus $0.03 per 10,000 requests past 20,000",
    "AWS::SecretsManager::Secret": "$0.40 a month per secret",
    "AWS::Route53::HostedZone": "$0.50 a month per zone",
    "AWS::Route53Resolver::ResolverEndpoint": "about $90 a month per endpoint",
    "AWS::WAFv2::WebACL": "$5 a month plus $1 per rule",
    "AWS::CloudWatch::Dashboard": "$3 a month past the first three",
    "AWS::Config::ConfigurationRecorder": "billed per recorded configuration change",
    "AWS::GuardDuty::Detector": "billed per event analyzed after the trial",
    "AWS::CloudTrail::Trail": "extra trails and data events bill per event",
    "AWS::DirectoryService::MicrosoftAD": "about $90 a month",
    "AWS::EFS::FileSystem": "billed per GB stored each month",
    "AWS::EC2::Volume": "billed per GB provisioned each month",
}

TYPE_LINE = re.compile(r"""^(\s+)["']?Type["']?:\s*['"]?(AWS::[A-Za-z0-9:]+)""")
KEY_LINE = re.compile(r"""^(\s*)["']?([A-Za-z0-9]+)["']?:\s*$""")
COMMENT = re.compile(r"(^|\s)#.*$")
TEMPLATE_SUFFIXES = (".yaml", ".yml", ".json", ".template")
ROOT = Path(__file__).resolve().parent.parent


class GateError(Exception):
    """The gate could not do its job (unreadable or missing input)."""


def strip_comments(text: str) -> str:
    """Drop YAML comments so a commented-out line can neither trip nor satisfy a rule.

    Naive on purpose: a "#" after whitespace ends the line. That can clip a
    quoted string holding " #", which costs nothing here because the rules only
    look for type names and property keys, never string contents.
    """
    return "\n".join(COMMENT.sub("", line) for line in text.splitlines())


def yaml_resources(text: str):
    """Yield (logical_id, type, line_number, block_text) for each resource.

    Line based on purpose: CloudFormation short tags (!Sub, !GetAtt) break a
    plain YAML load, and a resource is easy to find without one. The logical id
    is the nearest key above the Type line with less indentation, and the block
    runs until indentation returns to that key's level.
    """
    lines = strip_comments(text).splitlines()
    for i, line in enumerate(lines):
        m = TYPE_LINE.match(line)
        if not m:
            continue
        type_indent = len(m.group(1).expandtabs())
        logical_id, id_indent = None, None
        for j in range(i - 1, -1, -1):
            k = KEY_LINE.match(lines[j])
            if k and len(k.group(1).expandtabs()) < type_indent:
                logical_id, id_indent = k.group(2), len(k.group(1).expandtabs())
                break
        if logical_id is None:
            continue
        # The block starts at the logical id, not the Type line, so a property
        # written above Type still counts.
        block = lines[j + 1 : i + 1]
        for nxt in lines[i + 1 :]:
            indent = len(nxt.expandtabs()) - len(nxt.expandtabs().lstrip())
            if nxt.strip() and indent <= id_indent:
                break
            block.append(nxt)
        yield logical_id, m.group(2), i + 1, "\n".join(block)


def json_resources(text: str):
    """Same shape as yaml_resources, for a JSON template. Line number is 0."""
    doc = json.loads(text)
    found = doc.get("Resources", {}) if isinstance(doc, dict) else {}
    for logical_id, res in found.items():
        if isinstance(res, dict) and isinstance(res.get("Type"), str):
            yield logical_id, res["Type"], 0, json.dumps(res)


def load_approved(path: Path) -> set[tuple[str, str, str]]:
    approved = set()
    if not path.exists():
        return approved
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = raw.split("#", 1)[0].split()
        if len(parts) == 3:
            approved.add((parts[0], parts[1], parts[2]))
    return approved


def find_templates(root: Path) -> list[Path]:
    """Every file under deploy/ that looks like a CloudFormation template."""
    found = []
    for p in sorted((root / "deploy").rglob("*")):
        if (
            p.is_file()
            and p.suffix in TEMPLATE_SUFFIXES
            and "node_modules" not in p.parts
        ):
            text = p.read_text(encoding="utf-8", errors="replace")
            if "AWSTemplateFormatVersion" in text or "AWS::" in text:
                found.append(p)
    return found


def check(
    root: Path, templates: list[Path] | None = None, approved_path: Path | None = None
):
    """Return (blocked messages, notes, templates checked, approved charges seen)."""
    root = root.resolve()
    approved_path = approved_path or root / "deploy/aws/cost-approved.txt"
    templates = find_templates(root) if templates is None else templates
    approved = load_approved(approved_path)
    try:
        approved_rel = approved_path.resolve().relative_to(root).as_posix()
    except ValueError:
        approved_rel = approved_path.as_posix()
    seen: set[tuple[str, str, str]] = set()
    blocked: list[str] = []

    def standing(rel, where, logical_id, rtype, extra=""):
        key = (rel, logical_id, rtype)
        seen.add(key)
        if key not in approved:
            blocked.append(
                f"{where} {logical_id} ({rtype}) has a standing charge: "
                f"{STANDING_CHARGE[rtype]}{extra}\n"
                f"      to approve, add this line to {approved_rel}\n"
                f"      {rel} {logical_id} {rtype}  # why it is worth the money"
            )

    for tpl in templates:
        tpl = tpl if tpl.is_absolute() else root / tpl
        try:
            rel = tpl.resolve().relative_to(root).as_posix()
        except ValueError:
            rel = tpl.as_posix()
        try:
            text = tpl.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise GateError(f"cannot read template {rel}: {exc.strerror}") from exc

        is_json = text.lstrip().startswith("{")
        try:
            found = list(json_resources(text) if is_json else yaml_resources(text))
        except json.JSONDecodeError as exc:
            blocked.append(
                f"{rel} is not valid JSON ({exc.msg}), so it cannot be checked"
            )
            continue
        scan = text if is_json else strip_comments(text)

        # Functions log to an automatic group that never expires unless the
        # template declares the group itself, by LoggingConfig or by name.
        declares_lambda_group = any(
            t == "AWS::Logs::LogGroup" and "/aws/lambda/" in b for _, t, _, b in found
        )
        counted: dict[str, int] = {}
        for logical_id, rtype, lineno, block in found:
            where = f"{rel}:{lineno}" if lineno else rel
            if rtype in STANDING_CHARGE:
                counted[rtype] = counted.get(rtype, 0) + 1
                standing(rel, where, logical_id, rtype)
            if rtype == "AWS::Logs::LogGroup" and "RetentionInDays" not in block:
                blocked.append(
                    f"{where} {logical_id} (AWS::Logs::LogGroup) has no RetentionInDays, "
                    "so its logs are stored and billed forever"
                )
            if (
                rtype == "AWS::Lambda::Function"
                and "LoggingConfig" not in block
                and not declares_lambda_group
            ):
                blocked.append(
                    f"{where} {logical_id} (AWS::Lambda::Function) has no declared log group, "
                    "so it logs to an automatic group that never expires; add a LogGroup with "
                    "RetentionInDays and point LoggingConfig at it"
                )

        # Fail closed: a standing-charge type named more often than the parser
        # found resources for it is something the parser missed.
        for rtype in STANDING_CHARGE:
            mentions = len(re.findall(re.escape(rtype) + r"(?![A-Za-z0-9:])", scan))
            if mentions > counted.get(rtype, 0):
                standing(
                    rel,
                    rel,
                    "*",
                    rtype,
                    extra=" (named in the file in a form the gate cannot tie to a resource; "
                    "write it in block style, or approve it with * as the logical id)",
                )

    notes = [
        f"approved entry no longer in a template: {' '.join(stale)}"
        for stale in sorted(approved - seen)
    ]
    return blocked, notes, len(templates), len(seen)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("templates", nargs="*", type=Path)
    ap.add_argument("--approved", type=Path, default=None)
    ap.add_argument("--root", type=Path, default=ROOT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    try:
        blocked, notes, n_templates, n_seen = check(
            args.root, args.templates or None, args.approved
        )
    except GateError as exc:
        print(f"cost gate error: {exc}", file=sys.stderr)
        return 2

    for note in notes:
        print(f"cost gate note: {note}")
    if blocked:
        print("cost gate blocked this change:", file=sys.stderr)
        for item in blocked:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print(f"ok cost gate ({n_templates} templates, {n_seen} approved standing charges)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
