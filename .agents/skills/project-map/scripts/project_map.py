"""项目地图 REST 客户端，只依赖 Python 标准库。"""
import argparse
import http.client
import json
import os
from pathlib import Path
import stat
import sys
from urllib.parse import urlencode, urlsplit


def credentials():
    # 保留第一版客户端的显式配置。任何自定义地址都不能借用本机正式令牌。
    if "MAP_BASE_URL" in os.environ or "MAP_AI_TOKEN" in os.environ:
        return os.environ.get("MAP_BASE_URL", ""), os.environ.get("MAP_AI_TOKEN", "")
    path = Path.home() / ".config/evoai/project-map.token"
    if not path.is_file():
        raise ValueError("未找到本机项目地图令牌，请配置 MAP_BASE_URL 和 MAP_AI_TOKEN")
    with path.open("rb") as file:
        info = os.fstat(file.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            raise ValueError("项目地图令牌须为当前用户私有文件（权限 0600）")
        token = file.read().rstrip(b"\r\n")
        if not token.isascii():
            raise ValueError("项目地图令牌必须为 ASCII")
        return "https://zhuangbaowei.xyz/project-map", token.decode("ascii")


def request(method, path, data=None):
    address, token = credentials()
    base = urlsplit(address)
    local = base.scheme == "http" and base.hostname in {"127.0.0.1", "::1", "localhost"}
    if (not base.hostname or (base.scheme != "https" and not local)
            or base.username is not None or base.query or base.fragment):
        raise ValueError("请设置 MAP_BASE_URL 为服务根地址（HTTPS 或本机 HTTP）")
    if not token or not all("!" <= c <= "~" for c in token):
        raise ValueError("请设置 MAP_AI_TOKEN（无空白的可打印 ASCII）")

    connection = http.client.HTTPConnection if local else http.client.HTTPSConnection
    client = connection(base.hostname, base.port, timeout=15)
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json"}
    body = None
    if data is not None:
        body = json.dumps(data, ensure_ascii=False, allow_nan=False).encode()
        headers["Content-Type"] = "application/json"
    try:
        client.request(method, base.path.rstrip("/") + "/api/" + path, body, headers)
        response = client.getresponse()
        raw = response.read()
        try:
            return response.status, json.loads(raw)
        except (ValueError, UnicodeError):
            if response.status >= 300:
                return response.status, {"detail": response.reason}
            raise ValueError("服务响应不是 JSON，请检查地址并核实写入结果") from None
    finally:
        client.close()


def arguments():
    parser = argparse.ArgumentParser(description=(
        "项目地图，使用 MAP_BASE_URL 和 MAP_AI_TOKEN。两者均未设置时，"
        "从 ~/.config/evoai/project-map.token 读取本机令牌，仅连接正式服务。"))
    commands = parser.add_subparsers(required=True)
    for name, method, path in [
        ("overview", "GET", "overview"),
        ("projects", "GET", "projects"),
        ("project", "GET", "projects/{project_id}"),
        ("tree", "GET", "projects/{project_id}/tree"),
        ("find", "GET", "nodes/search"),
        ("node", "GET", "nodes/{node_id}"),
        ("create-project", "POST", "projects"),
        ("create-node", "POST", "projects/{project_id}/nodes"),
        ("patch-project", "PATCH", "projects/{project_id}"),
        ("patch-node", "PATCH", "nodes/{node_id}"),
    ]:
        command = commands.add_parser(name, help=f"{method} /api/{path}")
        command.set_defaults(method=method, path=path, data=None, keywords=None)
        if name == "find":
            command.add_argument("keywords", nargs="+", metavar="关键词",
                                 help="跨项目查找名称包含全部关键词的节点，顺序不限")
        for key in ("project_id", "node_id"):
            if "{" + key + "}" in path:
                command.add_argument(key, type=int)
        if method != "GET":
            command.add_argument("data", help="JSON 对象或 - 从标准输入读取，PATCH 须含 version")
    return parser.parse_args()


def main():
    args = arguments()
    path = args.path.format(**vars(args))
    if args.keywords:
        path += "?" + urlencode({"keyword": args.keywords}, doseq=True)
    data = None
    if args.data is not None:
        data = json.loads(sys.stdin.read() if args.data == "-" else args.data)
        if not isinstance(data, dict):
            raise ValueError("请求体须为 JSON 对象")
        if args.method == "PATCH" and "version" not in data:
            raise ValueError("请先读取目标并提供 version")

    status, result = request(args.method, path, data)
    if 200 <= status < 300:
        print(json.dumps(result, ensure_ascii=False))
        return 0

    error = {"status": status, "error": result}
    if status == 409 and args.method == "PATCH":
        try:
            code, latest = request("GET", path)
            if code == 200:
                error["latest"] = latest
            else:
                error["read_error"] = code
        except (ValueError, OSError, http.client.HTTPException) as exc:
            error["read_error"] = str(exc)
    print(json.dumps(error, ensure_ascii=False), file=sys.stderr)
    return 3 if status == 409 else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, http.client.HTTPException) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
