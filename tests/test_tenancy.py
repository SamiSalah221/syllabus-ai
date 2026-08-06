import re
from unittest.mock import patch

import pytest

from src.store import collection_name
from src.tenancy import (
    DEFAULT_TENANT,
    CollectionRegistry,
    TenantContext,
    TenantWriteDenied,
    is_demo_course,
    read_tenant,
    resolve_tenant,
    tenant_key,
    valid_install_id,
    write_tenant,
)

INSTALL_A = "9f8a1c2d-3e4b-4f56-9a7b-8c9d0e1f2a3b"
INSTALL_B = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d"


def test_tenant_key_is_stable_and_short():
    first = tenant_key(INSTALL_A, "canvas.asu.edu")
    again = tenant_key(INSTALL_A, "canvas.asu.edu")

    assert first == again
    assert len(first) == 16
    assert re.fullmatch(r"[0-9a-f]{16}", first)


def test_tenant_key_separates_installs_and_hosts():
    """Course ids collide across schools, so the namespace must not."""
    same_host_other_install = tenant_key(INSTALL_B, "canvas.asu.edu")
    same_install_other_host = tenant_key(INSTALL_A, "school.instructure.com")

    base = tenant_key(INSTALL_A, "canvas.asu.edu")
    assert base != same_host_other_install
    assert base != same_install_other_host


def test_tenant_key_ignores_host_casing_and_padding():
    assert tenant_key(INSTALL_A, "  Canvas.ASU.edu ") == tenant_key(
        INSTALL_A, "canvas.asu.edu"
    )


def test_valid_install_id_requires_a_uuid():
    assert valid_install_id(INSTALL_A)
    assert not valid_install_id("")
    assert not valid_install_id(None)
    assert not valid_install_id("not-a-uuid")
    assert not valid_install_id("../../etc/passwd")


def test_resolve_tenant_outside_hosted_mode_is_always_shared():
    """Local development, Streamlit, and the evals never send a header."""
    with patch("src.tenancy.HOSTED_MODE", False):
        context = resolve_tenant(INSTALL_A, "canvas.asu.edu")

    assert context.is_default
    assert context.key == DEFAULT_TENANT


def test_resolve_tenant_in_hosted_mode_namespaces_by_install():
    with patch("src.tenancy.HOSTED_MODE", True):
        context = resolve_tenant(INSTALL_A, "canvas.asu.edu")

    assert not context.is_default
    assert context.key == tenant_key(INSTALL_A, "canvas.asu.edu")
    assert context.install_id == INSTALL_A


def test_resolve_tenant_falls_back_to_shared_without_a_usable_id():
    """The public demo page sends no headers and must still be able to read."""
    with patch("src.tenancy.HOSTED_MODE", True):
        assert resolve_tenant(None, None).is_default
        assert resolve_tenant("garbage", "canvas.asu.edu").is_default


def test_demo_courses_read_from_the_shared_namespace():
    tenant = TenantContext(key="abc123def456", install_id=INSTALL_A)

    assert is_demo_course(800_000)
    assert not is_demo_course(12345)
    assert read_tenant(tenant, 800_002) == DEFAULT_TENANT
    assert read_tenant(tenant, 12345) == "abc123def456"


def test_the_reserved_band_is_narrow_enough_not_to_catch_real_courses():
    """Course ids at a large university reach six and seven digits. Reserving
    everything above 800000 locked real students out of their own course."""
    assert is_demo_course(800_000)
    assert is_demo_course(800_004)
    assert not is_demo_course(800_100)
    assert not is_demo_course(881_003)
    assert not is_demo_course(1_234_567)


def test_a_student_whose_course_id_collides_still_sees_their_own():
    tenant = TenantContext(key="abc123def456", install_id=INSTALL_A)

    # Nothing of their own, so they get the bundled sample.
    assert read_tenant(tenant, 800_001, tenant_has_own=False) == DEFAULT_TENANT
    # Their own syllabus wins, because it is the one they are looking at.
    assert read_tenant(tenant, 800_001, tenant_has_own=True) == "abc123def456"


def test_writing_a_demo_id_goes_to_the_callers_own_namespace():
    """The bundled courses do not need a refusal to be safe: a write from an
    install lands in that install's namespace and cannot reach the shared one."""
    tenant = TenantContext(key="abc123def456", install_id=INSTALL_A)

    with patch("src.tenancy.HOSTED_MODE", True):
        assert write_tenant(tenant, 800_000) == "abc123def456"


def test_hosted_mode_refuses_writes_without_an_install_id():
    """Otherwise an anonymous request would ingest into the shared demo corpus."""
    with patch("src.tenancy.HOSTED_MODE", True):
        with pytest.raises(TenantWriteDenied):
            write_tenant(TenantContext(key=DEFAULT_TENANT), 12345)


def test_local_mode_still_writes_to_the_shared_namespace():
    with patch("src.tenancy.HOSTED_MODE", False):
        assert write_tenant(TenantContext(key=DEFAULT_TENANT), 12345) == DEFAULT_TENANT


def test_collection_names_stay_within_chroma_limits():
    """Chroma allows 3 to 63 characters, alphanumeric at both ends."""
    name = collection_name(123456, tenant_key(INSTALL_A, "canvas.asu.edu"))

    assert 3 <= len(name) <= 63
    assert re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*[A-Za-z0-9]", name)


def test_collection_names_keep_the_original_shape_for_the_shared_namespace():
    """Local stores and the baked demo summaries predate tenancy."""
    assert collection_name(310) == "course_310"
    assert collection_name(310, DEFAULT_TENANT) == "course_310"
    assert collection_name(310, "abc123") == "tabc123_c310"


def test_collections_from_different_installs_do_not_collide():
    a = collection_name(12345, tenant_key(INSTALL_A, "canvas.asu.edu"))
    b = collection_name(12345, tenant_key(INSTALL_B, "canvas.asu.edu"))

    assert a != b


def test_registry_evicts_the_least_recently_touched():
    registry = CollectionRegistry(capacity=2)

    registry.touch("tenant-a", 1)
    registry.touch("tenant-a", 2)
    registry.touch("tenant-b", 3)
    # Touching the oldest again moves it out of the firing line.
    registry.touch("tenant-a", 1)
    registry.touch("tenant-b", 4)

    overflow = registry.overflow()

    assert ("tenant-a", 2) in overflow
    assert ("tenant-a", 1) not in overflow
    assert len(overflow) == 2


def test_registry_never_evicts_the_shared_namespace():
    """It holds the demo corpus and local data, neither of which is disposable."""
    registry = CollectionRegistry(capacity=1)

    registry.touch(DEFAULT_TENANT, 800_000)
    registry.touch(DEFAULT_TENANT, 800_001)

    assert registry.size() == 0
    assert registry.overflow() == []


def test_registry_counts_distinct_tenants():
    registry = CollectionRegistry(capacity=10)

    registry.touch("tenant-a", 1)
    registry.touch("tenant-a", 2)
    registry.touch("tenant-b", 1)

    assert registry.tenants() == 2
    assert registry.size() == 3
