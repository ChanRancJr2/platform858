"""Invoke the already selected local Docker Desktop engine. Never forward Docker output blindly."""

import json
import os
import subprocess


class EngineError(RuntimeError):
    pass


def call(*args, env=None, data=None, timeout=60, binary=False, debug_build=False):
    process = subprocess.run(["docker", *args], input=data, env=env, capture_output=True, timeout=timeout)
    if process.returncode:
        # No credentials, queries, image environment, HTTP data or database diagnostics in command logs.
        if debug_build and args[0] == "build":
            for line in process.stderr.decode("utf8", "replace").splitlines()[-16:]:
                if "ERROR" in line and "://" not in line and "secret" not in line.lower():
                    print(line[:168])
        raise EngineError(f"docker {args[0]} failed ({process.returncode})")
    return process.stdout if binary else process.stdout.decode("utf8").strip()


def local_only():
    if (any(k.startswith("PG") for k in os.environ)
            or any(os.getenv(k) for k in ("DATABASE_URL", "DOCKER_HOST", "DOCKER_CONTEXT",
                                          "BUILDX_BUILDER", "BUILDKIT_HOST"))):
        raise ValueError("external database or Docker settings are not supported")
    if call("context", "show") != "desktop-linux":
        raise ValueError("expected local Docker Desktop")
    endpoint = call("context", "inspect", "desktop-linux", "--format", "{{.Endpoints.docker.Host}}")
    if endpoint != "npipe:////./pipe/dockerDesktopLinuxEngine":
        raise ValueError("unexpected engine")
    if call("info", "--format", "{{.OSType}} {{.Architecture}}") != "linux x86_64":
        raise ValueError("Linux amd64 required")


def image(reference):
    data = json.loads(call("image", "inspect", reference))[0]
    if data["Os"] != "linux" or data["Architecture"] != "amd64":
        raise ValueError("wrong local image architecture")
    return data
