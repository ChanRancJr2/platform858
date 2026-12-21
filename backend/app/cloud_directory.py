"""Planning matrix for the six projects. It grants no model or data permissions."""
from typing import NamedTuple

from .cloud_contracts import CHAT, EMBED, RERANK
from .media_batch import MODELS as MEDIA


class Capability(NamedTuple):
    label: str
    model: str
    projects: tuple[str, ...]
    phase: str


PROJECTS = {
    "01": ("智能内容运营", "招生文案、标题与视频脚本"),
    "02": ("多模态创作", "字幕、板书、镜头与章节"),
    "03": ("企业数据中台", "标签、文档编码与知识检索"),
    "04": ("企业 AI 能力平台", "统一调用、授权、评测与记账"),
    "05": ("智能教研测评", "识题、组卷与评分建议"),
    "06": ("AI 私教", "引用问答、分层提示与复练"),
}

# Operator-reported console setting. Never a quota check or permission to issue requests.
FREE_STOP_REPORTED = frozenset({
    "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-1214",
    "kimi-k3.1-pro", "glm-5.4", "qwen4-max",
})

# 04 is the single model gateway, and covers the entire catalog.
CAPABILITIES = {
    "chat": Capability("文本", CHAT, tuple(PROJECTS), "首批"),
    "embedding": Capability("向量", EMBED, tuple(PROJECTS), "首批"),
    "plus": Capability("复杂生成", "qwen-plus", ("01", "04", "05", "06"), "对照"),
    "rerank": Capability("重排", RERANK, ("01", "03", "04", "05", "06"), "对照"),
    "asr": Capability("转写", MEDIA["asr"], ("02", "04"), "媒体"),
    "ocr": Capability("文字识别", MEDIA["ocr"], ("02", "04", "05", "06"), "媒体"),
    "vision": Capability("视觉", MEDIA["vision"], ("02", "04", "05", "06"), "媒体"),
    "tts": Capability("语音朗读", MEDIA["tts"], ("02", "04", "06"), "媒体"),
    "image": Capability("生图", "qwen-image-max", ("01", "02", "04"), "可选"),
    "video": Capability("视频生成", "Wan（型号待定）", ("01", "02", "04"), "可选"),
    **{f"candidate/{model}": Capability("候选", model, tuple(PROJECTS), "可选")
       for model in sorted(FREE_STOP_REPORTED - set(MEDIA.values()))},
    "search": Capability("联网检索", "模型工具（待评审）", ("01", "04"), "可选"),
}


def for_project(project):
    if project not in PROJECTS:
        raise ValueError("unknown_project")
    return tuple(k for k, info in CAPABILITIES.items() if project in info.projects)
