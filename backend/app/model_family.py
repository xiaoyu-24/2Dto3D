"""Model family detection and cross-family verification helpers."""
import re
from urllib.parse import urlparse

CANONICAL_FAMILIES = frozenset({
    "deepseek",
    "anthropic",
    "openai",
    "google",
    "qwen",
    "zhipu",
    "moonshot",
})

SINGLE_VENDOR_PROVIDERS = CANONICAL_FAMILIES
_OPENAI_TOKEN_RE = re.compile(r"(?:^|[-_.])(?:gpt|chatgpt|o1|o3|o4)(?:$|[-_.\d])")


def _match_model_token(text: str) -> str | None:
    if "deepseek" in text:
        return "deepseek"
    if "claude" in text:
        return "anthropic"
    if "gemini" in text:
        return "google"
    if "qwen" in text:
        return "qwen"
    if "glm" in text:
        return "zhipu"
    if "kimi" in text or "moonshot" in text:
        return "moonshot"
    if _OPENAI_TOKEN_RE.search(text):
        return "openai"
    return None


def _base_url_family(base_url: str | None) -> str | None:
    raw = (base_url or "").strip().lower()
    if not raw:
        return None
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    host = (parsed.hostname or "").lower()
    if not host:
        return None
    # Only unambiguous single-vendor official endpoints fall back by host; relays/openrouter stay unknown.
    if host == "api.deepseek.com" or host.endswith(".deepseek.com"):
        return "deepseek"
    if host == "api.anthropic.com" or host.endswith(".anthropic.com"):
        return "anthropic"
    if host == "api.openai.com" or host.endswith(".openai.com"):
        return "openai"
    if host in ("generativelanguage.googleapis.com", "aiplatform.googleapis.com"):
        return "google"
    if host == "dashscope.aliyuncs.com" or host.endswith(".dashscope.aliyuncs.com"):
        return "qwen"
    return None


def detect_model_family(
    model_name: str | None,
    provider_type: str | None = None,
    base_url: str | None = None,
) -> str:
    """Resolve canonical model family: model_name first, single-vendor provider/url fallback, else 'unknown'."""
    raw = (model_name or "").strip().lower()
    if raw:
        parts = [seg for seg in raw.split("/") if seg]
        if parts:
            matched = _match_model_token(parts[-1])
            if matched:
                return matched
            for seg in parts[:-1]:
                if seg in SINGLE_VENDOR_PROVIDERS:
                    return seg
                matched = _match_model_token(seg)
                if matched:
                    return matched

    ptype = (provider_type or "").strip().lower()
    if ptype in SINGLE_VENDOR_PROVIDERS:
        return ptype

    url_family = _base_url_family(base_url)
    if url_family:
        return url_family
    return "unknown"


def check_cross_family(
    modeling_model: str | None,
    reviewer_model: str | None,
    *,
    modeling_provider: str | None = None,
    reviewer_provider: str | None = None,
    modeling_base_url: str | None = None,
    reviewer_base_url: str | None = None,
) -> tuple[bool, str]:
    """Return (ok, reason). Requires two distinct, known model families."""
    fam_m = detect_model_family(modeling_model, modeling_provider, modeling_base_url)
    fam_r = detect_model_family(reviewer_model, reviewer_provider, reviewer_base_url)
    if fam_m == "unknown" or fam_r == "unknown":
        return (
            False,
            f"无法确认模型家族（建模={modeling_model or '?'}[{fam_m}]，评审={reviewer_model or '?'}[{fam_r}]），拒绝认定不同源",
        )
    if fam_m == fam_r:
        return (
            False,
            f"评审模型与建模模型同源（同属 {fam_m} 家族：{modeling_model} vs {reviewer_model}；同家族不同档位不算不同源）",
        )
    return (True, f"不同源校验通过（建模={fam_m}，评审={fam_r}）")


def assert_cross_family(
    modeling_model: str | None,
    reviewer_model: str | None,
    *,
    modeling_provider: str | None = None,
    reviewer_provider: str | None = None,
    modeling_base_url: str | None = None,
    reviewer_base_url: str | None = None,
) -> tuple[str, str]:
    """Validate distinct known families or raise ValueError; returns (modeling_family, reviewer_family)."""
    fam_m = detect_model_family(modeling_model, modeling_provider, modeling_base_url)
    fam_r = detect_model_family(reviewer_model, reviewer_provider, reviewer_base_url)
    ok, reason = check_cross_family(
        modeling_model,
        reviewer_model,
        modeling_provider=modeling_provider,
        reviewer_provider=reviewer_provider,
        modeling_base_url=modeling_base_url,
        reviewer_base_url=reviewer_base_url,
    )
    if not ok:
        raise ValueError(reason)
    return fam_m, fam_r


def is_cross_family(
    modeling_model: str | None,
    reviewer_model: str | None,
    *,
    modeling_provider: str | None = None,
    reviewer_provider: str | None = None,
    modeling_base_url: str | None = None,
    reviewer_base_url: str | None = None,
) -> bool:
    """Boolean wrapper around check_cross_family."""
    ok, _ = check_cross_family(
        modeling_model,
        reviewer_model,
        modeling_provider=modeling_provider,
        reviewer_provider=reviewer_provider,
        modeling_base_url=modeling_base_url,
        reviewer_base_url=reviewer_base_url,
    )
    return ok
