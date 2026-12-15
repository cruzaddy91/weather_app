#!/usr/bin/env python3
"""Cost gate for CloudFormation templates.

Blocks a template that adds a resource with a standing charge (billed by the
hour or month whether or not anything uses it) until that resource is listed in
the approved file. Also blocks a log group with no retention period, because
logs kept forever are a bill that only grows.

Standard library only, so the commit hook and CI can both run it with any
python3 and no virtual environment.

Usage:
    cost_gate.py                         # every .yaml/.yml under deploy/aws
    cost_gate.py path/to/template.yaml   # named templates only
    cost_gate.py --approved FILE ...     # default: deploy/aws/cost-approved.txt

Approved file: one resource per line, "<template path> <LogicalId> <Type>",
with the reason after a "#".
"""

from __future__ import annotations

import argparse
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

TYPE_LINE = re.compile(r"""^(\s+)Type:\s*['"]?(AWS::[A-Za-z0-9:]+)""")
KEY_LINE = re.compile(r"^(\s*)([A-Za-z0-9]+):\s*(#.*)?$")


def resources(text: str):
    """Yield (logical_id, type, line_number, block_text) for each resource.

    Line based on purpose: CloudFormation short tags (!Sub, !GetAtt) break a
    plain YAML load, and a resource is easy to find without one. The logical id
    is the nearest key above the Type line with less indentation, and the block
    runs until indentation returns to that key's level.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = TYPE_LINE.match(line)
        if not m:
            continue
        type_indent = len(m.group(1))
        logical_id, id_indent = None, None
        for j in range(i - 1, -1, -1):
            k = KEY_LINE.match(lines[j])
            if k and len(k.group(1)) < type_indent:
                logical_id, id_indent = k.group(2), len(k.group(1))
                break
        if logical_id is None:
            continue
        block = [line]
        for nxt in lines[i + 1 :]:
            stripped = nxt.strip()
            is_content = stripped and not stripped.startswith("#")
            if is_content and len(nxt) - len(nxt.lstrip()) <= id_indent:
                break
            block.append(nxt)
        yield logical_id, m.group(2), i + 1, "\n".join(block)


def load_approved(path: Path) -> set[tuple[str, str, str]]:
    approved = set()
    if not path.exists():
        return approved
    for raw in path.read_text().splitlines():
        parts = raw.split("#", 1)[0].split()
        if len(parts) == 3:
            approved.add((parts[0], parts[1], parts[2]))
    return approved


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("templates", nargs="*", type=Path)
    ap.add_argument(
        "--approved", type=Path, default=Path("deploy/aws/cost-approved.txt")
    )
    args = ap.parse_args()

    templates = args.templates or sorted(
        p for p in Path("deploy/aws").glob("*") if p.suffix in (".yaml", ".yml")
    )
    approved = load_approved(args.approved)
    seen: set[tuple[str, str, str]] = set()
    blocked: list[str] = []

    for tpl in templates:
        rel = tpl.as_posix()
        for logical_id, rtype, lineno, block in resources(tpl.read_text()):
            if rtype in STANDING_CHARGE:
                key = (rel, logical_id, rtype)
                seen.add(key)
                if key not in approved:
                    blocked.append(
                        f"{rel}:{lineno} {logical_id} ({rtype}) has a standing charge: "
                        f"{STANDING_CHARGE[rtype]}\n"
                        f"      to approve, add this line to {args.approved.as_posix()}\n"
                        f"      {rel} {logical_id} {rtype}  # why it is worth the money"
                    )
            if rtype == "AWS::Logs::LogGroup" and "RetentionInDays" not in block:
                blocked.append(
                    f"{rel}:{lineno} {logical_id} (AWS::Logs::LogGroup) has no RetentionInDays, "
                    "so its logs are stored and billed forever"
                )

    for stale in sorted(approved - seen):
        print(
            f"cost gate note: approved entry no longer in a template: {' '.join(stale)}"
        )

    if blocked:
        print("cost gate blocked this change:", file=sys.stderr)
        for item in blocked:
            print(f"  - {item}", file=sys.stderr)
        return 1

    print(
        f"ok cost gate ({len(templates)} templates, {len(seen)} approved standing charges)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
