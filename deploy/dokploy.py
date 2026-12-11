#!/usr/bin/env python3
"""Minimal Dokploy API client for the LMS compose stack (stdlib only).

Config:
  DOKPLOY_API_KEY  environment variable (secret, never stored in the repo)
  deploy/dokploy.json  {"url": "https://dokploy.example.com", "composeId": "..."}

Commands:
  find                 list compose services (composeId, appName, name) to fill dokploy.json
  current-tag          print LMS_TAG from the compose environment
  set-tag TAG          set LMS_TAG in the compose environment (other variables untouched)
  push-compose         upload deploy/docker-compose.yml as the compose file
  deploy [TITLE]       start a deployment
  wait [TIMEOUT_SEC]   wait for the latest deployment; exit 0 on done, 1 on error/timeout
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def config():
    key = os.environ.get("DOKPLOY_API_KEY")
    if not key:
        sys.exit("DOKPLOY_API_KEY is not set")
    with open(os.path.join(HERE, "dokploy.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    return cfg["url"].rstrip("/"), cfg.get("composeId"), key


def call(method, proc, payload=None):
    url, _, key = config()
    full = f"{url}/api/{proc}"
    data = None
    if method == "GET" and payload:
        full += "?" + urllib.parse.urlencode(payload)
    elif payload is not None:
        data = json.dumps(payload).encode()
    req = urllib.request.Request(full, data=data, method=method, headers={
        "x-api-key": key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read().decode()
    except urllib.error.HTTPError as e:
        sys.exit(f"{proc}: HTTP {e.code}: {e.read().decode()[:500]}")
    return json.loads(body) if body else None


def compose_id():
    cid = config()[1]
    if not cid:
        sys.exit("composeId missing in deploy/dokploy.json (run: dokploy.py find)")
    return cid


def walk(node):
    if isinstance(node, dict):
        if "composeId" in node and "appName" in node:
            yield node
        for v in node.values():
            yield from walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from walk(v)


def cmd_find():
    for c in walk(call("GET", "project.all")):
        print(f'{c["composeId"]}\t{c.get("appName")}\t{c.get("name")}')


def get_env():
    return call("GET", "compose.one", {"composeId": compose_id()}).get("env") or ""


def cmd_current_tag():
    m = re.search(r"^LMS_TAG=(.*)$", get_env(), re.M)
    print(m.group(1).strip() if m else "")


def cmd_set_tag(tag):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", tag):
        sys.exit(f"invalid tag: {tag}")
    env = get_env()
    if re.search(r"^LMS_TAG=.*$", env, re.M):
        env = re.sub(r"^LMS_TAG=.*$", f"LMS_TAG={tag}", env, flags=re.M)
    else:
        env = env.rstrip("\n") + f"\nLMS_TAG={tag}\n"
    call("POST", "compose.saveEnvironment", {"composeId": compose_id(), "env": env})
    print(f"LMS_TAG={tag}")


def cmd_push_compose():
    with open(os.path.join(HERE, "docker-compose.yml"), encoding="utf-8") as f:
        call("POST", "compose.update", {"composeId": compose_id(), "composeFile": f.read()})
    print("compose file uploaded")


def cmd_deploy(title="LMS upgrade"):
    call("POST", "compose.deploy", {"composeId": compose_id(), "title": title})
    print("deployment queued")


def cmd_wait(timeout="1800"):
    deadline = time.time() + int(timeout)
    time.sleep(10)
    while time.time() < deadline:
        deps = call("GET", "deployment.allByCompose", {"composeId": compose_id()}) or []
        if deps:
            latest = max(deps, key=lambda d: d.get("createdAt", ""))
            status = latest.get("status")
            if status in ("done", "error"):
                print(f'{status}\t{latest.get("title")}\t{latest.get("createdAt")}')
                sys.exit(0 if status == "done" else 1)
        time.sleep(15)
    sys.exit("timeout waiting for deployment")


COMMANDS = {
    "find": cmd_find,
    "current-tag": cmd_current_tag,
    "set-tag": cmd_set_tag,
    "push-compose": cmd_push_compose,
    "deploy": cmd_deploy,
    "wait": cmd_wait,
}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    COMMANDS[sys.argv[1]](*sys.argv[2:])
