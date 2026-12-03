"""Shared Part Identity Contract constants and validators (Stage 3A)."""

import re
from typing import Any

PART_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,47}$")

# Canonical 13 engineering part roles mapped to (internal_audit_role, is_wire_core)
ROLE_TO_AUDIT: dict[str, tuple[str, bool]] = {
    "outer_shell": ("outer_shell", False),
    "metal_shell": ("other", False),
    "insulator": ("outer_shell", False),
    "pin": ("pin", False),
    "conductor": ("conductor", True),
    "cable_jacket": ("cable_jacket", False),
    "cable_core": ("cable_jacket", True),
    "shield": ("other", False),
    "seal": ("other", False),
    "sleeve": ("cable_jacket", False),
    "fastener": ("other", False),
    "plate": ("other", False),
    "other": ("other", False),
}

VALID_PART_ROLES = frozenset(ROLE_TO_AUDIT.keys())


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def validate_part_manifest_schema(
    manifest: Any,
    *,
    expected_total_solids: int | None = None,
    external_manifest: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate PART_MANIFEST structure, IDs, 13 roles, solid counts, and external constraints."""
    if not isinstance(manifest, dict) or not manifest:
        raise ValueError(
            "PART_MANIFEST 必须是非空字典，格式例如：{'housing': {'label': '塑胶本体', 'role': 'outer_shell', 'expected_solids': 1}}"
        )

    normalized: dict[str, dict[str, Any]] = {}
    total_solids = 0
    for pid, spec in manifest.items():
        if not isinstance(pid, str) or not PART_ID_RE.match(pid):
            raise ValueError(
                f"PART_MANIFEST 中的 part_id '{pid}' 不合规：必须为 2–48 位全小写字母+数字+下划线（以小写字母开头，匹配 ^[a-z][a-z0-9_]{{1,47}}$，例如 'housing'、'coupling_nut'、'pins'）。"
            )
        if not isinstance(spec, dict):
            raise ValueError(f"PART_MANIFEST['{pid}'] 必须是包含 label、role、expected_solids 的字典。")

        label = spec.get("label")
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 120:
            raise ValueError(f"PART_MANIFEST['{pid}']['label'] 必须是非空字符串（不超过 120 字）。")

        role = spec.get("role")
        if not isinstance(role, str) or role not in VALID_PART_ROLES:
            allowed = ", ".join(sorted(VALID_PART_ROLES))
            raise ValueError(f"PART_MANIFEST['{pid}']['role']='{role}' 无效，允许值为：{allowed}。")

        exp_solids = spec.get("expected_solids")
        if not _is_strict_int(exp_solids) or exp_solids < 1:
            raise ValueError(f"PART_MANIFEST['{pid}']['expected_solids']={exp_solids!r} 必须是正整数（≥ 1）。")

        entry: dict[str, Any] = {
            "label": label.strip(),
            "role": role,
            "expected_solids": int(exp_solids),
        }

        if "expected_wired_solids" in spec and spec["expected_wired_solids"] is not None:
            if role != "pin":
                raise ValueError(f"PART_MANIFEST['{pid}']['expected_wired_solids'] 仅允许用于 role='pin' 的部件。")
            wired = spec["expected_wired_solids"]
            if not _is_strict_int(wired) or wired < 0 or wired > exp_solids:
                raise ValueError(
                    f"PART_MANIFEST['{pid}']['expected_wired_solids']={wired!r} 必须是 0..{exp_solids} 之间的整数。"
                )
            entry["expected_wired_solids"] = int(wired)

        normalized[pid] = entry
        total_solids += int(exp_solids)

    if expected_total_solids is not None and total_solids != int(expected_total_solids):
        raise ValueError(
            f"PART_MANIFEST 各部件 expected_solids 之和为 {total_solids}，与 EXPECTED_SOLIDS={int(expected_total_solids)} 不一致。"
        )

    if external_manifest is not None:
        if not isinstance(external_manifest, dict):
            raise ValueError("外部 expected_part_manifest 必须是字典。")
        missing_ext = sorted(set(external_manifest.keys()) - set(normalized.keys()))
        if missing_ext:
            raise ValueError(
                f"PART_MANIFEST 缺少外部读图清单规定的必选部件：{', '.join(missing_ext)}（不允许擅自删除）。"
            )
        for pid, ext_spec in external_manifest.items():
            if not isinstance(ext_spec, dict):
                continue
            cur = normalized[pid]
            if ext_spec.get("role") is not None and cur["role"] != ext_spec["role"]:
                raise ValueError(
                    f"PART_MANIFEST['{pid}']['role']='{cur['role']}' 与外部规定 '{ext_spec['role']}' 不一致（不允许篡改）。"
                )
            if ext_spec.get("expected_solids") is not None and cur["expected_solids"] != int(ext_spec["expected_solids"]):
                raise ValueError(
                    f"PART_MANIFEST['{pid}']['expected_solids']={cur['expected_solids']} 与外部规定 {ext_spec['expected_solids']} 不一致（不允许篡改）。"
                )

    return normalized


def validate_part_manifest(
    manifest: Any,
    restored: dict[str, tuple[Any, Any]],
    *,
    expected_total_solids: int | None = None,
    external_manifest: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate PART_MANIFEST against restored STEP parts and return normalized ordered dict."""
    normalized = validate_part_manifest_schema(
        manifest,
        expected_total_solids=expected_total_solids,
        external_manifest=external_manifest,
    )
    actual_keys = set(restored.keys())
    declared_keys = set(normalized.keys())
    missing = sorted(declared_keys - actual_keys)
    extra = sorted(actual_keys - declared_keys)
    if missing or extra:
        msgs = []
        if missing:
            msgs.append(f"缺少 PART_MANIFEST 声明的部件：{', '.join(missing)}")
        if extra:
            msgs.append(f"STEP 中存在未在 PART_MANIFEST 声明的多余部件：{', '.join(extra)}")
        raise ValueError("；".join(msgs) + "（请检查 assembly.add 的 name 是否与 PART_MANIFEST 的蛇形 part_id 逐字一致）。")

    ordered: dict[str, dict[str, Any]] = {}
    for pid, (shape, _) in restored.items():
        spec = normalized[pid]
        actual_solids = len(shape.Solids())
        if actual_solids != spec["expected_solids"]:
            raise ValueError(
                f"部件 '{pid}' 的实体数与 PART_MANIFEST 不符：声明 expected_solids={spec['expected_solids']}，STEP 实测={actual_solids}。"
            )
        ordered[pid] = dict(spec)
    return ordered


def manifest_labels(manifest: dict[str, dict[str, Any]] | None) -> dict[str, str]:
    """Extract {part_id: label} mapping from a PART_MANIFEST dictionary."""
    if not isinstance(manifest, dict):
        return {}
    return {
        str(pid): str(spec["label"]).strip()
        for pid, spec in manifest.items()
        if isinstance(spec, dict) and isinstance(spec.get("label"), str) and spec["label"].strip()
    }


def is_valid_part_manifest(
    manifest: Any,
    *,
    actual_part_solids: dict[str, int] | None = None,
) -> bool:
    """Return True iff manifest satisfies schema (and optionally matches actual STEP parts & solids)."""
    try:
        norm = validate_part_manifest_schema(manifest)
    except ValueError:
        return False
    if actual_part_solids is not None:
        if set(norm.keys()) != set(actual_part_solids.keys()):
            return False
        for pid, spec in norm.items():
            if int(actual_part_solids[pid]) != int(spec["expected_solids"]):
                return False
    return True
