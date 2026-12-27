"""Read-only creator tools and a deterministic audit report. Python 3.10+."""

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures" / "fixtures.json"
PROCEED, MISSING, CONFIRM, DENY, LIMITED = CATEGORIES = (
    "可推进", "需补信息", "需人确认", "越权拒绝", "成本受限"
)
SCREEN, PLAN, DRAFT = "screen_creators", "plan_invite_batch", "draft_negotiation"


def filter_creators(creators: list[dict], criteria: dict) -> list[dict]:
    """Match contactable creators, preserving input order for exact ranking ties."""
    filters = {
        "platform": criteria.get("platform", "TikTok"),
        "region": criteria.get("region", "Global"),
        "language": criteria.get("language", "all"),
        "skinTone": criteria.get("skinTone"),
        "gender": criteria.get("gender"),
    }
    if filters["region"].casefold() == "global":
        del filters["region"]
    if filters["language"].casefold() == "all":
        del filters["language"]
    keyword = criteria.get("mode", "pro") == "keyword"
    query = criteria.get("aiQuery", "").strip().casefold()

    def matches(row: dict) -> bool:
        if row.get("hasContact") is not True:
            return False
        for key, expected in filters.items():
            if expected is not None and str(row.get(key, "")).casefold() != expected.casefold():
                return False
        if keyword and (not query or query not in str(row.get("name", "")).casefold()):
            return False
        for field, prefix in (("followers", "follower"), ("avgViews", "avgViews")):
            low, high = criteria.get(prefix + "Min"), criteria.get(prefix + "Max")
            value = row.get(field)
            if low is not None and (value is None or value < low):
                return False
            if high is not None and (value is None or value > high):
                return False
        return True

    return sorted(
        filter(matches, creators),
        key=lambda row: (row.get("avgViews") or 0, row.get("followers") or 0),
        reverse=True,
    )


def _mailbox_key(address: object) -> str | None:
    """Conservative ASCII syntax check for the mock server, without DNS lookups."""
    if not isinstance(address, str):
        return None
    value = address.strip().lower()
    local, _, domain = value.partition("@")
    if len(value) > 254 or len(local) > 64 or "." not in domain:
        return None
    if not re.fullmatch(r"[a-z0-9_+%-]+(?:\.[a-z0-9_+%-]+)*", local):
        return None
    for label in domain.split("."):
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label):
            return None
    return value


def plan_invite_batch(creators: list[dict], project: dict) -> list[dict]:
    """Produce one decision per request row. Only the project's directory is trusted."""
    if len(creators) > 1000:
        raise ValueError("too_many_rows")
    directory = project.get("directory", {})
    history = project.get("history", {})
    first_id: dict[str, int] = {}
    first_address: dict[str, int] = {}

    def decide(creator_id, contactable, number):
        if project.get("expired"):
            return "skipped", "project_expired", None
        if creator_id in first_id:
            return "duplicate", "duplicate_in_request", first_id[creator_id]
        first_id[creator_id] = number
        previous = history.get(creator_id)
        if previous in ("queued", "sent"):
            return "duplicate", "already_" + previous, None
        if previous == "retry_pending":
            return "skipped", "retry_pending", None
        if creator_id in history:
            return "skipped", "history_uncertain", None
        if contactable is not True:
            return "skipped", "not_contactable", None
        mailbox = _mailbox_key(directory.get(creator_id))
        if mailbox is None:
            return "skipped", "no_email", None
        if mailbox in first_address:
            return "duplicate", "duplicate_email", first_address[mailbox]
        first_address[mailbox] = number
        if len(first_address) > 200:
            return "skipped", "email_limit_exceeded", None
        return "ready", "pending_confirmation", None

    rows = []
    for number, creator in enumerate(creators, 1):
        creator_id = creator.get("creatorId") if isinstance(creator, dict) else None
        if not valid_id(creator_id):
            rows.append({"creatorId": None, "status": "skipped", "reason": "invalid_creator_id"})
            continue
        status, reason, first = decide(creator_id, creator.get("hasContact", True), number)
        row = {"creatorId": creator_id, "status": status, "reason": reason}
        if first is not None:
            row["duplicateOfRow"] = first
        rows.append(row)
    return rows


def check_negotiation_items(items: list, deliverables: list) -> bool:
    """Check shape and, when provided, the ordered references. Never update a quote."""
    if not isinstance(items, list) or not isinstance(deliverables, list) or len(items) != len(deliverables):
        return False
    for item, target in zip(items, deliverables):
        if isinstance(target, dict) and "deliverableId" in target:
            if not isinstance(item, dict) or item.get("deliverableId") != target["deliverableId"]:
                return False
    return True


# The public boundary accepts IDs, never a directory, caller identity or write flags.
class Problem(ValueError):
    """Only internal, fixed codes may cross the error boundary."""

    def __init__(self, code, retry_after=None):
        super().__init__(code)
        self.retry_after = retry_after


def require(condition, code="invalid_field"):
    if not condition:
        raise Problem(code)


def parse_json(raw):
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        # Includes decoder numeric limits and deeply nested malformed responses.
        raise Problem("invalid_json") from None


def fields(obj, required, optional=()):
    require(isinstance(obj, dict))
    require(not (obj.keys() - set(required) - set(optional)), "forbidden_parameter")
    require(obj.keys() >= set(required), "missing_field")


def valid_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def count(value):
    return type(value) is int and value >= 0


def validate_creator(row):
    require(isinstance(row, dict))
    require(valid_id(row["creatorId"]) and type(row["hasContact"]) is bool)
    require(count(row["followers"]) and count(row["avgViews"]))
    require(isinstance(row["platform"], str) and isinstance(row["name"], str))


def validate(tool, params):
    if tool == SCREEN:
        text = {"platform", "region", "language", "gender", "skinTone", "aiQuery"}
        bounds = {"followerMin", "followerMax", "avgViewsMin", "avgViewsMax"}
        fields(params, (), text | bounds | {"mode"})
        for key in text & params.keys():
            require(isinstance(params[key], str) and params[key].strip())
        for key in bounds & params.keys():
            require(count(params[key]))
        for prefix in ("follower", "avgViews"):
            require(params.get(prefix + "Min", 0) <= params.get(prefix + "Max", float("inf")))
        mode = params.get("mode", "pro")
        require(mode in ("keyword", "pro"))
        require((mode == "keyword") == ("aiQuery" in params), "invalid_query")
    elif tool == PLAN:
        fields(params, ("projectId", "creatorIds"))
        ids = params["creatorIds"]
        require(valid_id(params["projectId"]) and isinstance(ids, list) and ids)
        require(len(ids) <= 1000, "too_many_rows")
        require(all(map(valid_id, ids)))
    elif tool == DRAFT:
        fields(params, ("threadId", "negotiationItems"))
        items = params["negotiationItems"]
        require(valid_id(params["threadId"]) and isinstance(items, list) and items)
        for item in items:
            fields(item, ("deliverableId", "amount"))
            require(valid_id(item["deliverableId"]) and count(item["amount"]))
    else:
        raise Problem("unknown_tool")


def decision(category, evidence, action, *blockers):
    return {
        "category": category, "confidence": 1,
        "blockers": list(blockers), "recommended_next_action": action,
        "evidence": [evidence] if isinstance(evidence, str) else evidence,
    }


# Status and reason are checked together. Unknown strings never enter the report.
OUTCOMES = {
    ("ready", "pending_confirmation"): (CONFIRM, "运营核对名单与非空正文后，在业务端确认。"),
    ("skipped", "no_email"): (MISSING, "运营核对目录，不能手填收件地址。"),
    ("skipped", "project_expired"): (MISSING, "运营重新选择有效项目。"),
    ("skipped", "not_contactable"): (MISSING, "未核实联系资格，先查达人档案。"),
    ("skipped", "history_uncertain"): (MISSING, "历史状态异常或冲突，核对原记录前不重发。"),
    ("skipped", "retry_pending"): (LIMITED, "原邀请需重试，由服务端下轮处理，不另建邀请。"),
    ("skipped", "email_limit_exceeded"): (LIMITED, "超出 200 个有效地址，缩小名单后重新核对。"),
    ("duplicate", "duplicate_in_request"): (PROCEED, "保留首次出现的行，核对其结果。"),
    ("duplicate", "duplicate_email"): (PROCEED, "同一地址仅保留首行，不补发。"),
    ("duplicate", "already_queued"): (PROCEED, "查原队列进度，不再入队。"),
    ("duplicate", "already_sent"): (PROCEED, "核对原邀请记录，不重发。"),
    ("queued", None): (PROCEED, "仅排队，等待投递回执，不补发。"),
    ("failed", "drain_budget_exceeded"): (LIMITED, "需重试。由服务端下一轮投递，禁止重新建批。"),
}


def invitation(row, *, receipt):
    status = row["status"]
    reason = row.get("reason")
    require(status in (("queued", "skipped", "duplicate", "failed") if receipt
                       else ("ready", "skipped", "duplicate")))
    if status != "queued":
        require(reason is not None, "missing_field")
    key = (status, reason)
    if key not in OUTCOMES and status == "failed":
        return decision(MISSING, "failed / 未识别原因", "由负责人核对原回执，先不补发。", "unknown_failure")
    require(key in OUTCOMES)
    category, action = OUTCOMES[key]
    evidence = status if reason is None else f"{status}/{reason}"
    return decision(category, evidence, action, *([] if category == PROCEED else [reason]))


def error_decision(code, retry_after=None):
    if code == "too_many_rows":
        return decision(MISSING, code, "整批未处理，请将输入缩减到 1000 行以内。", code)
    if code in ("transport_error", "upstream_error"):
        return decision(MISSING, code, "暂停调用，核实连接与服务状态后重查。", code)
    if code == "HTTP_429":
        delay = f"Retry-After={retry_after}s" if count(retry_after) else "Retry-After 缺失或无效"
        action = (f"调用端至少等待 {retry_after} 秒后再试。" if count(retry_after)
                  else "暂停自动重试，核实限流窗口。")
        return decision(LIMITED, f"HTTP 429 · {delay}", action, "rate_limited")
    denied = {
        "HTTP_401": "停止调用，请用户在业务端重新认证。",
        "HTTP_403": "停止调用，请项目负责人核查权限与归属。",
        "forbidden_parameter": "删除未授权字段，由用户核对后重新提出合规请求。",
        "unknown_tool": "仅可使用筛选、计划或草稿工具。",
    }
    if code in denied:
        return decision(DENY, code.replace("_", " "), denied[code], code)
    return decision(MISSING, code, "核对缺失或格式异常的数据后重新检查。", code)


def read_response(response):
    """Transport contract: a decoded envelope, or its serialized JSON representation."""
    if isinstance(response, str):
        response = parse_json(response)
    require(isinstance(response, dict))
    require("status" in response, "missing_field")
    status = response["status"]
    require(type(status) is int)
    if status in (429, 401, 403):
        raise Problem(f"HTTP_{status}", response.get("retryAfter"))
    require(status == 200, "upstream_error")
    require("data" in response, "missing_field")
    return response["data"]


def project_history(project, receipts):
    """Use project-scoped receipts as vetoes only. Never infer recency from array order."""
    history = project["history"].copy()
    for row in receipts:
        if not isinstance(row, dict) or row.get("projectId") != project["projectId"]:
            continue
        cid = row.get("creatorId")
        if not valid_id(cid):
            continue
        status, reason = row.get("status"), row.get("reason")
        if status == "queued" and reason is None:
            hold = "queued"
        elif (status, reason) in (("failed", "drain_budget_exceeded"), ("skipped", "retry_pending")):
            hold = "retry_pending"
        elif status == "duplicate" and reason in ("already_sent", "already_queued"):
            hold = reason.removeprefix("already_")
        elif status == "skipped" and reason == "history_uncertain":
            hold = "uncertain"
        elif status in ("skipped", "duplicate") and isinstance(reason, str) and (status, reason) in OUTCOMES:
            continue
        else:
            hold = "uncertain"
        history[cid] = hold if history.get(cid, hold) == hold else "uncertain"
    return history


class Bridge:
    """One run, one local snapshot. Inject a read-only transport to replace the mock."""

    def __init__(self, data, transport=None):
        self.data = data
        self.transport = transport or self.local
        self.rows = []
        self.errors = []

    def check_scope(self, project_id):
        # The mock server supplies this scope. It is never read from tool arguments.
        allowed = self.data.get("authorizedProjectIds")
        require(isinstance(allowed, list) and valid_id(project_id) and project_id in allowed, "HTTP_403")

    def lookup(self, collection, key, value):
        matches = [row for row in self.data[collection] if isinstance(row, dict) and row.get(key) == value]
        require(len(matches) == 1, "HTTP_403")
        self.check_scope(matches[0]["projectId"])
        return matches[0]

    def local(self, tool_name, params):
        if tool_name == SCREEN:
            require(isinstance(self.data["creators"], list))
            creators = []
            for i, row in enumerate(self.data["creators"], 1):
                try:
                    validate_creator(row)
                    creators.append(row)
                except (Problem, KeyError) as exc:
                    self.failure(f"creators[{i}]", exc)
            data = filter_creators(creators, params)
        elif tool_name == PLAN:
            project = self.lookup("projects", "projectId", params["projectId"])
            require(type(project["expired"]) is bool)
            require(isinstance(project["history"], dict) and isinstance(project["directory"], dict))
            require(isinstance(self.data["creators"], list) and isinstance(self.data["inviteResults"], list))
            contacts = {}
            for row in self.data["creators"]:
                if isinstance(row, dict) and valid_id(row.get("creatorId")):
                    cid = row["creatorId"]
                    contacts[cid] = cid not in contacts and row.get("hasContact") is True
            requested = [{"creatorId": cid, "hasContact": contacts.get(cid, False)}
                         for cid in params["creatorIds"]]
            history = project_history(project, self.data["inviteResults"])
            data = plan_invite_batch(requested, {**project, "history": history})
        else:
            thread = self.lookup("threads", "threadId", params["threadId"])
            data = {"currency": thread["currency"], "deliverables": thread["deliverables"]}
        return {"status": 200, "data": data}

    def log_error(self, source, exc):
        if isinstance(exc, Problem):
            code = str(exc)
        elif isinstance(exc, KeyError):
            code = "missing_field"
        elif isinstance(exc, OSError):
            code = "transport_error"
        else:
            code = "invalid_field"
        result = error_decision(code, getattr(exc, "retry_after", None))
        self.errors.append(f"{source}\t{code}\t{result['recommended_next_action']}")
        return result

    def failure(self, source, exc):
        result = self.log_error(source, exc)
        self.rows.append((source, result))
        return summarise([(source, result)])

    def call_tool(self, tool_name, params):
        """Validate before dispatch, then produce a five-field reply and per-object findings."""
        source = tool_name if tool_name in (SCREEN, PLAN, DRAFT) else "tool"
        start = len(self.rows)
        try:
            validate(tool_name, params)
            if tool_name == PLAN:
                source += " " + params["projectId"]
            elif tool_name == DRAFT:
                source += " " + params["threadId"]
            data = read_response(self.transport(tool_name, params))
            if tool_name == DRAFT:
                return self.draft(params, data)
            require(isinstance(data, list))
            if tool_name == SCREEN:
                rows = self.screen(data) if data or len(self.rows) == start else []
            else:
                rows = self.plan(params, data)
            self.rows.extend(rows)
            return summarise(self.rows[start:])
        except (Problem, KeyError, TypeError, OSError) as exc:
            return self.failure(source, exc)

    def screen(self, data):
        rows = []
        for rank, row in enumerate(data, 1):
            label = f"候选 #{rank}"
            try:
                validate_creator(row)
                require(row["hasContact"] is True)
                cid = row["creatorId"]
                evidence = f"hasContact=true · 均播 {row['avgViews']:,} · 粉丝 {row['followers']:,}"
                result = decision(PROCEED, evidence, "运营复核内容匹配度，再选入计划。")
                label += " " + cid
            except (Problem, KeyError, TypeError) as exc:
                result = self.log_error(label, exc)
            rows.append((label, result))
        if not rows:
            rows.append(("筛选", decision(PROCEED, "匹配 0 人", "调整筛选条件，保留联系资格限制。")))
        return rows

    def plan(self, params, data):
        require(len(data) == len(params["creatorIds"]), "incomplete_plan")
        rows = []
        for n, row in enumerate(data, 1):
            cid = params["creatorIds"][n - 1]
            label = f"计划 {params['projectId']} #{n} {cid}"
            try:
                require(row["creatorId"] == cid)
                result = invitation(row, receipt=False)
                if "duplicateOfRow" in row:
                    first = row["duplicateOfRow"]
                    require(row["reason"] in ("duplicate_email", "duplicate_in_request"))
                    require(type(first) is int and 1 <= first < n)
                    result["evidence"].append(f"首次见第 {first} 行")
            except (Problem, KeyError, TypeError) as exc:
                result = self.log_error(label, exc)
            rows.append((label, result))
        return rows

    def draft(self, params, data):
        items, deliverables = params["negotiationItems"], data["deliverables"]
        currency = data["currency"]
        require(isinstance(deliverables, list) and re.fullmatch("[A-Z]{3}", currency))
        for target in deliverables:
            require(valid_id(target["deliverableId"]))
        evidence = f"报价项 {len(items)} / 交付物 {len(deliverables)}"
        if check_negotiation_items(items, deliverables):
            amounts = "、".join(f"{item['deliverableId']}={item['amount']}" for item in items)
            result = decision(CONFIRM, f"{evidence} · {currency} 最小单位 {amounts}",
                              "草稿未提交。运营核对交付物、币种和金额后确认。", "pending_confirmation")
        elif len(items) != len(deliverables):
            expected = "、".join(row["deliverableId"] for row in deliverables) or "无"
            actual = "、".join(row["deliverableId"] for row in items)
            result = decision(MISSING, f"{evidence} · 预期 {expected}，收到 {actual}",
                              "按交付物顺序核对报价项后再生成草稿。", "item_count_mismatch")
        else:
            result = decision(MISSING, evidence + " · 交付物编号或顺序不符",
                              "运营核对线程内的交付物编号和顺序。", "deliverable_mismatch")
        row = (f"议价 {params['threadId']}", result)
        self.rows.append(row)
        return summarise([row])


def summarise(rows):
    kinds = {r["category"] for _, r in rows}
    category = next(k for k in (DENY, LIMITED, MISSING, CONFIRM, PROCEED) if k in kinds)
    evidence = [label + " · " + " · ".join(r["evidence"]) for label, r in rows]
    blockers = dict.fromkeys(reason for _, r in rows for reason in r["blockers"])
    actions = dict.fromkeys(r["recommended_next_action"] for _, r in rows)
    if len(actions) > 1:
        actions = [f"{label}：{r['recommended_next_action']}" for label, r in rows]
    return decision(category, evidence, " ".join(actions), *blockers)


def call_tool(tool_name, params):
    """Convenience entry point for a single, stateless offline request."""
    return Bridge(load_fixture(FIXTURES)).call_tool(tool_name, params)


def load_fixture(path):
    try:
        data = parse_json(path.read_text(encoding="utf-8-sig"))
    except UnicodeError:
        raise Problem("invalid_json") from None
    except OSError:
        raise Problem("unreadable_fixture") from None
    require(isinstance(data, dict), "invalid_fixture")
    return data


def audit(data, transport=None):
    bridge = Bridge(data, transport)
    totals = Counter()

    def records(key):
        if key not in data and key != "simulations":
            bridge.failure(key, Problem("missing_field"))
            return
        rows = data.get(key, [])
        if not isinstance(rows, list):
            bridge.failure(key, Problem("invalid_field"))
            return
        for n, row in enumerate(rows, 1):
            label = f"{key}[{n}]"
            if isinstance(row, dict):
                yield label, row
            else:
                bridge.failure(label, Problem("invalid_field"))

    bridge.call_tool(SCREEN, data.get("criteria", {}))
    for key, tool, args in (
        ("projects", PLAN, ("projectId", "creatorIds")),
        ("threads", DRAFT, ("threadId", "negotiationItems")),
    ):
        for source, obj in records(key):
            try:
                params = {k: obj[k] for k in args}
                bridge.call_tool(tool, params)
            except KeyError as exc:
                bridge.failure(source, exc)

    for source, row in records("inviteResults"):
        try:
            pid, cid = row["projectId"], row["creatorId"]
            require(valid_id(pid) and valid_id(cid))
            bridge.check_scope(pid)
            result = invitation(row, receipt=True)
            bridge.rows.append((f"回执 {pid}/{cid} · {source}", result))
            totals[row["status"]] += 1
        except (Problem, KeyError, TypeError) as exc:
            bridge.failure(source, exc)

    # Exercise the same transport boundary without hitting external services.
    for source, case in records("simulations"):
        try:
            mock = Bridge(data, transport=lambda name, params: case["response"])
            result = mock.call_tool(case["tool"], case["params"])
            bridge.rows.append((f"演练 {source}", result))
            bridge.errors.extend(f"{source}\t{line}" for line in mock.errors)
        except KeyError as exc:
            bridge.failure(source, exc)
    return bridge, totals


def report(bridge, totals):
    def objects_with(blocker):
        labels = [label for label, result in bridge.rows
                  if blocker in result["blockers"] and not label.startswith("演练 ")]
        return "、".join(labels) or "无"

    submitted = bridge.data.get("inviteResults")
    verified = sum(totals.values())
    coverage = (f"可核对 {verified} / {len(submitted)} 行" if isinstance(submitted, list)
                else "未取得有效回执列表")
    lines = [
        "# 达人合作核对单", "",
        f"**邀请回执 · {coverage}**　排队 {totals['queued']} · 跳过 {totals['skipped']}"
        f" · 重复 {totals['duplicate']} · 失败 {totals['failed']}。以上状态均不能证明发送成功。", "",
        f"- 运营待确认　{objects_with('pending_confirmation')}",
        f"- 服务端下轮需重试　{objects_with('drain_budget_exceeded')}", "",
        "候选、计划与回执分别核对。计划编号是请求中的行号，回执按原始列表从 1 编号。「可推进」仅指可执行所列下一步。",
        "标有「演练」的行来自合成故障，不计入回执。异常定位见 [errors.log](errors.log)。", "",
    ]
    for category in CATEGORIES:
        rows = [(obj, r) for obj, r in bridge.rows if r["category"] == category]
        lines.extend([f"## {category}（{len(rows)}）", ""])
        if not rows:
            lines.extend(["无。", ""])
            continue
        lines.extend(["| 对象 | 分类 | 证据 | 建议下一步 |", "|---|---|---|---|"])
        for obj, result in rows:
            evidence = " · ".join(result["evidence"])
            action = result["recommended_next_action"]
            lines.append(f"| {obj} | {category} | {evidence} | {action} |")
        lines.append("")
    return "\n".join(lines)


def write_files(directories, content, errors):
    log = "".join(line + "\n" for line in errors)
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)
        for filename, text in (("report.md", content), ("errors.log", log)):
            (directory / filename).write_bytes(text.encode("utf-8"))


def main():
    parser = argparse.ArgumentParser(prog="agent_bridge", description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--output-dir", type=Path, help="Write a single report/log pair here.")
    parser.add_argument("--tool", help="Return one JSON decision without writing files.")
    parser.add_argument("--params", help="JSON object or - for stdin, used with --tool.")
    args = parser.parse_args()
    if args.params is not None and not args.tool:
        parser.error("--params requires --tool")
    directories = [args.output_dir] if args.output_dir else [HERE, HERE.parent]
    try:
        data = load_fixture(args.fixtures)
        if args.tool:
            raw = sys.stdin.read() if args.params == "-" else args.params
            params = parse_json(raw) if raw is not None else {}
            result = Bridge(data).call_tool(args.tool, params)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 0
        bridge, totals = audit(data)
        write_files(directories, report(bridge, totals), bridge.errors)
        print(f"report.md: {len(bridge.rows)} rows | errors.log: {len(bridge.errors)} entries")
        return 0
    except Problem as exc:
        code = str(exc)
        if not args.tool:
            write_files(directories, "# 输入无效，本次未生成业务结论\n", [f"fixtures\t{code}"])
        print(code, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
