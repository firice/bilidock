from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKSLASH = chr(92)


def _dockerfile_lines() -> list[str]:
    return (ROOT / "Dockerfile").read_text().split(chr(10))


def test_no_empty_continuation_line():
    lines = _dockerfile_lines()
    for index, line in enumerate(lines):
        if not line.rstrip().endswith(BACKSLASH):
            continue
        nxt = lines[index + 1] if index + 1 < len(lines) else ""
        assert nxt.strip() != "", f"Dockerfile 第 {index + 1} 行续行符后面是空行"
        assert nxt.startswith((" ", chr(9))), f"Dockerfile 第 {index + 1} 行续行符后面没有缩进"


def test_dockerfile_instructions_are_known():
    allowed = {
        "FROM",
        "RUN",
        "CMD",
        "LABEL",
        "EXPOSE",
        "ENV",
        "ADD",
        "COPY",
        "ENTRYPOINT",
        "VOLUME",
        "USER",
        "WORKDIR",
        "ARG",
        "ONBUILD",
        "STOPSIGNAL",
        "HEALTHCHECK",
        "SHELL",
    }
    for index, line in enumerate(_dockerfile_lines()):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[0].isspace():
            continue
        keyword = stripped.split(" ", 1)[0].upper()
        assert keyword in allowed, f"Dockerfile 第 {index + 1} 行指令未知: {keyword}"


def test_dockerfile_has_no_buildkit_only_syntax_directive():
    first = _dockerfile_lines()[0].strip()
    assert not first.startswith("# syntax="), "不要用 # syntax= 指令，会额外拉取前端镜像"


def test_dockerfile_runs_as_non_root_via_entrypoint():
    text = (ROOT / "Dockerfile").read_text()
    assert "bilidock-entrypoint" in text, "入口脚本没有接进 ENTRYPOINT"
    assert re.search(r"^USER" + r"s+", text, re.M) is None, "不要写死 USER，降权交给入口脚本"


def test_entrypoint_script_is_valid_shell():
    script = ROOT / "docker" / "entrypoint.sh"
    assert script.exists()
    assert script.stat().st_mode & 0o111, "入口脚本必须可执行"
    proc = subprocess.run(["sh", "-n", str(script)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_dockerfile_requires_frozen_frontend_lockfile():
    text = (ROOT / "Dockerfile").read_text()
    assert "pnpm install --frozen-lockfile" in text
    assert "--no-frozen-lockfile" not in text


def test_entrypoint_preserves_arguments_without_unsafe_fallback():
    text = (ROOT / "docker" / "entrypoint.sh").read_text()
    assert 'setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups -- "$@"' in text
    assert "exec " + chr(92) + "$*" not in text


def test_compose_exposes_the_host_port():
    import yaml

    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
    service = compose["services"]["bilidock"]
    ports = service["ports"]
    assert ports, "compose 必须映射端口"
    mapping = ports[0] if isinstance(ports, list) else ports
    assert mapping == "127.0.0.1:${BILIDOCK_HOST_PORT:-3090}:8080"
    assert service["image"]
    assert service["volumes"] == ["./data:${BILIDOCK_DATA_DIR:-/data}"]
    assert service["healthcheck"]["test"][-1].endswith("/api/health")
    assert service["environment"]["BILIDOCK_AUTH_DISABLED"] == "${BILIDOCK_AUTH_DISABLED:-false}"
    assert service["environment"]["BILIDOCK_APP_TOKEN"] == "${BILIDOCK_APP_TOKEN:-}"
    assert service["environment"]["BILIDOCK_TRUST_PROXY_HEADERS"] == "${BILIDOCK_TRUST_PROXY_HEADERS:-false}"
    assert (
        service["environment"]["BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS"] == "${BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS:-false}"
    )
    for key in (
        "BILIDOCK_ASR_LANGUAGE",
        "BILIDOCK_ASR_WORKERS",
        "BILIDOCK_ASR_MAX_UPLOAD_MB",
        "BILIDOCK_ASR_KEEP_AUDIO",
        "BILIDOCK_ASR_COMPUTE_TYPE",
        "BILIDOCK_OPENAI_ASR_MODEL",
        "BILIDOCK_OPENAI_CHAT_MODEL",
        "BILIDOCK_OPENAI_TIMEOUT",
        "BILIDOCK_TRUST_PROXY_HEADERS",
        "BILIDOCK_ALLOW_PRIVATE_AI_ENDPOINTS",
        "BILIDOCK_TRANSLATE_API_BASE",
        "BILIDOCK_TRANSLATE_API_KEY",
        "BILIDOCK_TRANSLATE_MODEL",
        "BILIDOCK_TRANSLATE_TIMEOUT",
    ):
        assert key in service["environment"]
    assert service["environment"]["BILIDOCK_XFYUN_APP_ID"] == "${BILIDOCK_XFYUN_APP_ID:-100IME}"
    assert (
        service["environment"]["BILIDOCK_XFYUN_API_KEY"]
        == "${BILIDOCK_XFYUN_API_KEY:-15461402826c8360ebcf1270cbba88e5}"
    )
    assert (
        service["environment"]["BILIDOCK_XFYUN_API_SECRET"]
        == "${BILIDOCK_XFYUN_API_SECRET:-sH8v2wSSxxHTy1UNf6dFaSqVjlmR7BB}"
    )


def test_compose_build_override_only_changes_image_and_build():
    import yaml

    override = yaml.safe_load((ROOT / "docker-compose.build.yml").read_text())["services"]["bilidock"]
    assert override == {
        "image": "bilidock:local",
        "build": {"context": ".", "dockerfile": "Dockerfile"},
    }


def test_compose_gpu_override_only_adds_gpu_settings():
    import yaml

    override = yaml.safe_load((ROOT / "docker-compose.gpu.yml").read_text())["services"]["bilidock"]
    assert override["environment"] == {
        "BILIDOCK_ASR_DEVICE": "cuda",
        "BILIDOCK_ASR_COMPUTE_TYPE": "float16",
    }
    device = override["deploy"]["resources"]["reservations"]["devices"][0]
    assert device == {"driver": "nvidia", "count": 1, "capabilities": ["gpu"]}


def test_dockerfile_does_not_trust_unrestricted_forwarded_headers():
    text = (ROOT / "Dockerfile").read_text()
    assert "--forwarded-allow-ips" not in text
    assert "--proxy-headers" not in text


def test_default_cross_origin_policy_is_restricted():
    from app.config import Settings

    settings = Settings(data_dir=ROOT / ".test-data")
    assert settings.cors_origins == ""
    assert settings.trust_proxy_headers is False
    assert settings.xfyun_app_id == "100IME"
    assert settings.xfyun_api_key == "15461402826c8360ebcf1270cbba88e5"
    assert settings.xfyun_api_secret == "sH8v2wSSxxHTy1UNf6dFaSqVjlmR7BB"
    main = (ROOT / "backend" / "app" / "main.py").read_text()
    assert 'allow_origins=origins or ["*"]' not in main


def test_auth_is_enabled_in_docker_examples():
    env_example = (ROOT / ".env.example").read_text()
    readme = (ROOT / "README.md").read_text()
    assert "BILIDOCK_AUTH_DISABLED=false" in env_example
    assert "BILIDOCK_AUTH_DISABLED` | `false`" in readme
    assert "API 认证默认开启" in readme


def test_docker_context_excludes_local_credentials_and_cache_is_minimal():
    dockerignore = (ROOT / ".dockerignore").read_text()
    for pattern in ("**/*.key", "**/.npmrc", "**/.yarnrc*", "**/*credentials*", "**/*.pem", "**/*.p12", "**/*.pfx"):
        assert pattern in dockerignore
    workflow = (ROOT / ".github" / "workflows" / "docker.yml").read_text()
    assert "cache-to: type=gha,mode=min" in workflow
    assert "cache-to: type=gha,mode=max" not in workflow
