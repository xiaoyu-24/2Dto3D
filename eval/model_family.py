"""Thin re-export of canonical model family detection and cross-family verification helpers."""
try:
    from backend.app.model_family import (
        CANONICAL_FAMILIES,
        SINGLE_VENDOR_PROVIDERS,
        assert_cross_family,
        check_cross_family,
        detect_model_family,
        is_cross_family,
    )
except ImportError:
    from app.model_family import (
        CANONICAL_FAMILIES,
        SINGLE_VENDOR_PROVIDERS,
        assert_cross_family,
        check_cross_family,
        detect_model_family,
        is_cross_family,
    )

__all__ = [
    "CANONICAL_FAMILIES",
    "SINGLE_VENDOR_PROVIDERS",
    "assert_cross_family",
    "check_cross_family",
    "detect_model_family",
    "is_cross_family",
]
