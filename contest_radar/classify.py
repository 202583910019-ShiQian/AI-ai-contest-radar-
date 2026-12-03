from __future__ import annotations

import json
import logging
import os
import re

from .models import Contest

log = logging.getLogger(__name__)

GPU_LEVELS = ("none", "optional", "required", "heavy")
DATA_SCALES = ("small", "medium", "large", "unknown")

_GPU_HEAVY = [r"\b(70|72|65)b\b", r"\bpre-?train", r"多卡", r"预训练", r"\b8\s*[x×]\s*(a|h)100", r"千亿"]
_GPU_REQUIRED = [r"\bfine-?tun", r"\bllm\b", r"大模型", r"微调", r"\bvideo\b", r"视频", r"\b3d\b", r"diffusion",
                 r"扩散", r"detection", r"segmentation", r"检测", r"分割", r"具身", r"\bvlm", r"多模态", r"multimodal",
                 r"\bgpu\b", r"\basr\b", r"speech", r"语音"]
_GPU_NONE = [r"tabular", r"表格数据", r"数据分析", r"data analytics", r"forecast", r"预测", r"optimization", r"优化",
             r"\bsql\b", r"可视化", r"visuali[sz]ation"]
_AGENT_HINTS = [r"\bagent", r"智能体", r"\bskill", r"\bapi\b", r"prompt", r"提示词", r"应用", r"harness"]


def text_of(c: Contest) -> str:
    return " ".join([c.title, c.description, " ".join(c.tags), c.host]).lower()


def keyword_hits(text: str, keywords: list[str]) -> int:
    hits = 0
    for kw in keywords:
        kw = kw.lower()
        # ASCII keywords must start a word ("rag" must not hit "average"); short ones must also end it,
        # longer ones may be prefixes ("recommend" hits "recommendation").
        if re.fullmatch(r"[a-z0-9 .+#-]+", kw):
            tail = r"(?![a-z0-9])" if len(kw) <= 4 else ""
            if re.search(rf"(?<![a-z0-9]){re.escape(kw)}{tail}", text):
                hits += 1
        elif kw in text:
            hits += 1
    return hits


def rule_categories(c: Contest, categories: dict) -> list[str]:
    text = text_of(c)
    return [name for name, spec in categories.items() if keyword_hits(text, spec.get("keywords") or [])]


def rule_gpu(c: Contest) -> str:
    text = text_of(c)
    if any(re.search(p, text) for p in _GPU_HEAVY):
        return "heavy"
    agent = any(re.search(p, text) for p in _AGENT_HINTS)
    if any(re.search(p, text) for p in _GPU_REQUIRED):
        # Agent/app contests that call hosted LLM APIs usually don't need local GPUs.
        return "optional" if agent else "required"
    if any(re.search(p, text) for p in _GPU_NONE) or agent:
        return "none"
    return "optional"


def data_scale_from_bytes(n: int | None) -> str:
    if n is None:
        return "unknown"
    if n < 1 << 30:
        return "small"
    if n < 20 << 30:
        return "medium"
    return "large"


def apply_rules(c: Contest, categories: dict) -> None:
    c.categories = rule_categories(c, categories)
    c.gpu = rule_gpu(c)
    if c.data_bytes is not None:
        c.data_scale = data_scale_from_bytes(c.data_bytes)


class LLMClassifier:
    """Batch-classifies contests via any OpenAI-compatible chat API (DeepSeek by default)."""

    def __init__(self, http, cfg: dict, categories: dict):
        self.http = http
        self.cfg = cfg
        self.categories = categories
        self.key = os.environ.get(cfg.get("api_key_env") or "", "")

    @property
    def available(self) -> bool:
        return bool(self.cfg.get("enabled") and self.key)

    def prompt(self, batch: list[Contest]) -> str:
        cats = "\n".join(f"- {k}: {v.get('label', k)}" for k, v in self.categories.items())
        items = [{"id": i, "platform": c.platform, "title": c.title, "tags": c.tags[:8],
                  "description": c.description[:700]} for i, c in enumerate(batch)]
        return (
            "你是AI竞赛分析助手。根据每个比赛的信息输出JSON，格式为 {\"items\": [...]}，每项包含：\n"
            "id(原样返回), categories(从下列类别名中选0-3个，必须原样使用类别名), "
            "gpu(none=不需要GPU/optional=有更好/required=需要单卡GPU/heavy=需要多卡或大显存), "
            "difficulty(1-5，1=入门 5=专家), data_scale(small<1GB/medium 1-20GB/large>20GB/unknown), "
            "summary(不超过40字的中文简介，说明任务和产出)。\n"
            f"可选类别：\n{cats}\n\n比赛列表：\n{json.dumps(items, ensure_ascii=False)}"
        )

    def classify(self, batch: list[Contest]) -> dict[int, dict]:
        base = self.cfg["base_url"].rstrip("/")
        url = base + ("/chat/completions" if base.endswith("/v1") else "/v1/chat/completions")
        payload = {
            "model": self.cfg["model"],
            "messages": [{"role": "system", "content": "只输出JSON。"},
                         {"role": "user", "content": self.prompt(batch)}],
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        resp = self.http.post_json(url, payload, headers={"Authorization": f"Bearer {self.key}"},
                                   timeout=self.cfg.get("timeout", 90))
        content = resp["choices"][0]["message"]["content"]
        return parse_llm_items(content, len(batch), set(self.categories))


def parse_llm_items(content: str, n: int, allowed: set[str]) -> dict[int, dict]:
    m = re.search(r"\{.*\}", content, re.S)
    data = json.loads(m.group(0) if m else content)
    out: dict[int, dict] = {}
    for item in data.get("items") or []:
        try:
            i = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if not 0 <= i < n:
            continue
        res: dict = {"categories": [x for x in item.get("categories") or [] if x in allowed][:3]}
        if item.get("gpu") in GPU_LEVELS:
            res["gpu"] = item["gpu"]
        try:
            d = int(item.get("difficulty"))
            if 1 <= d <= 5:
                res["difficulty"] = d
        except (TypeError, ValueError):
            pass
        if item.get("data_scale") in DATA_SCALES:
            res["data_scale"] = item["data_scale"]
        if isinstance(item.get("summary"), str):
            res["summary"] = item["summary"].strip()[:80]
        out[i] = res
    return out


def merge_llm(c: Contest, res: dict, categories: dict) -> None:
    # The LLM decides, but a category named outright in the title is kept even if the LLM drops it.
    title = c.title.lower()
    in_title = {n for n, spec in categories.items() if keyword_hits(title, spec.get("keywords") or [])}
    c.categories = sorted(set(res.get("categories") or []) | in_title)
    c.gpu = res.get("gpu", c.gpu)
    if c.difficulty is None and res.get("difficulty"):
        c.difficulty = res["difficulty"]
    if c.data_scale == "unknown" and res.get("data_scale"):
        c.data_scale = res["data_scale"]
    c.summary = res.get("summary") or c.summary
