from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_render_blueprint_is_staging_and_uses_persistent_disk():
    config = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert "school-result-system-staging" in config
    assert "mountPath: /var/data" in config
    assert "DATA_DIR" in config
    assert "healthCheckPath: /healthz" in config
    assert "workers 1" in config
    # Neon is intentionally not configured before PostgreSQL acceptance.
    assert "DATABASE_URL" not in config


def test_render_guide_documents_postgres_and_object_storage_gates():
    guide = (ROOT / "docs" / "RENDER_DEPLOYMENT.md").read_text(encoding="utf-8")
    assert "pre-production/staging" in guide
    assert "Cloudflare R2" in guide
    assert "tenant-isolation" in guide
    assert "Neon" in guide
