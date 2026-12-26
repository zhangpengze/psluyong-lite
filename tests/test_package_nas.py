import sys
from zipfile import ZipFile

import pytest

from scripts import package_nas


def test_include_env_preserves_local_settings(tmp_path):
    source = tmp_path / ".env"
    raw = ("# 定制配置\nTZ=UTC\nBUSINESS_TIMEZONE=Asia/Tokyo\nMAX_UPLOAD_MB=32\n"
           "RETENTION_DAYS=0\nENABLE_SCHEDULER=0\nBACKUP_DIR=/app/backup\n"
           "IMAGES_MIRROR_DIR=/app/mirror\nCUSTOM='a=b # c'\n")
    source.write_text(raw, encoding="utf-8")
    assert package_nas._render_env(source) == raw + "PSLUYONG_IMAGE_TAG=local\n"
    tagged = raw + "PSLUYONG_IMAGE_TAG=v2\n"
    source.write_text(tagged, encoding="utf-8")
    assert package_nas._render_env(source) == tagged


@pytest.mark.parametrize('mode', ['--no-data', '--code-only'])
def test_nas_archive_contains_build_inputs_and_operations(tmp_path, monkeypatch, mode):
    archive = tmp_path / 'nas.zip'
    monkeypatch.setattr(sys, 'argv', ['package_nas.py', mode, '--out', str(archive)])
    assert package_nas.main() == 0
    with ZipFile(archive) as package:
        names = set(package.namelist())
        assert '.env' not in names
        assert not any(name.startswith('data/') or name.startswith('server/data/') for name in names)
        assert {'.env.example', '.dockerignore', 'docker-compose.yml', 'server/run.py'} <= names
        dockerfile = package.read('Dockerfile').decode()
        for line in dockerfile.splitlines():
            if line.startswith('COPY '):
                source = line.split()[1]
                assert source in names or source + '/' in names
        for script in ('preflight_check.py', 'rotate_secrets.py'):
            assert f'scripts/{script}' in names
            assert f'COPY scripts/{script} ' in dockerfile
        instructions = package.read('0-操作步骤.txt').decode()
        assert 'docker compose exec server python scripts/preflight_check.py' in instructions
        assert 'docker compose exec app ' not in instructions
