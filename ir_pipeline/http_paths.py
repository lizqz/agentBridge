"""无 URL 文档的 HTTP 路径合成：按接口功能生成有语义的英文路径。

规则优先、确定性输出：从交易名称中识别「主体名词 + 限定词 + 动作」，
拼成 ``/api/<subject>-<qualifier>-<action>``；识别不到时退回交易码。
"""

from __future__ import annotations

import re

#: 主语名词：决定路径的主干（按长度降序匹配，长词优先）。
_SUBJECT_TOKENS: tuple[tuple[str, str], ...] = (
    ("商业贷款", "loan"),
    ("住房公积金", "fund"),
    ("公积金", "fund"),
    ("还贷", "loan"),
    ("贷款", "loan"),
    ("借款", "loan"),
    ("还款", "repayment"),
    ("提取", "withdrawal"),
    ("账户", "account"),
    ("账号", "account"),
    ("合同", "contract"),
    ("签约", "contract"),
    ("客户", "customer"),
    ("额度", "quota"),
    ("利率", "rate"),
    ("余额", "balance"),
    ("订单", "order"),
    ("凭证", "voucher"),
    ("银行", "bank"),
)

#: 限定词：进一步区分同类接口。
_QUALIFIER_TOKENS: tuple[tuple[str, str], ...] = (
    ("单笔", "detail"),
    ("明细", "detail"),
    ("详情", "detail"),
    ("批量", "batch"),
    ("分页", "page"),
    ("汇总", "summary"),
    ("历史", "history"),
    ("状态", "status"),
    ("额度", "quota"),
)

#: 动作：决定路径动词。
_ACTION_TOKENS: tuple[tuple[str, str], ...] = (
    ("查询", "query"),
    ("检索", "query"),
    ("获取", "query"),
    ("读取", "query"),
    ("查看", "query"),
    ("上传", "upload"),
    ("下载", "download"),
    ("报送", "report"),
    ("推送", "push"),
    ("提交", "submit"),
    ("登记", "register"),
    ("申请", "apply"),
    ("注销", "cancel"),
    ("撤销", "cancel"),
    ("终止", "terminate"),
    ("变更", "update"),
    ("修改", "update"),
    ("更新", "update"),
    ("同步", "sync"),
    ("签到", "sign-in"),
    ("签退", "sign-out"),
    ("对账", "reconcile"),
    ("反馈", "feedback"),
    ("核查", "verify"),
    ("审核", "audit"),
    ("认证", "auth"),
    ("鉴权", "auth"),
    ("支付", "pay"),
)

_SLUG_RE = re.compile(r"[^a-z0-9]+")


def _tokens_in(text: str, table: tuple[tuple[str, str], ...]) -> list[str]:
    """按表中顺序取命中的英文词，去重且保持稳定顺序。"""
    hits: list[str] = []
    remaining = text
    for word, token in table:
        if word and word in remaining:
            if token not in hits:
                hits.append(token)
            remaining = remaining.replace(word, " ")
    return hits


def _primary_subject(text: str) -> str:
    """只取一个主语名词，避免「商业贷款 + 提取」叠成无意义长路径。"""
    for word, token in _SUBJECT_TOKENS:
        if word and word in text:
            return token
    return ""


def _slug(value: str) -> str:
    text = _SLUG_RE.sub("-", str(value or "").strip().lower()).strip("-")
    return text[:64].strip("-")


def semantic_endpoint_path(transaction_name: str, transaction_code: str) -> str:
    """按接口功能生成 ``/api/...`` 英文路径。

    示例：``查询提取人商业贷款信息`` -> ``/api/loan-query``；
    ``单笔按时间段获取还贷数据`` -> ``/api/loan-detail-query``。
    """
    name = str(transaction_name or "")
    parts: list[str] = []
    subject = _primary_subject(name)
    if subject:
        parts.append(subject)
    for token in (
        _tokens_in(name, _QUALIFIER_TOKENS)
        + _tokens_in(name, _ACTION_TOKENS)
    ):
        if token not in parts:
            parts.append(token)
    if parts:
        return "/api/" + "-".join(parts)
    fallback = _slug(str(transaction_code or ""))
    return f"/api/{fallback}" if fallback else "/api/transaction"
