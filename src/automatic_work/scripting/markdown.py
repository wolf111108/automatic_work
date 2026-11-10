"""Human-readable Markdown view of a ScriptPackage, generated from the same
version of the structured payload (never edited independently)."""

from ..storage import canonical_bytes


def render_markdown(payload: dict) -> str:
    lines: list[str] = []
    lines.append(f"# {payload['selected_title']}")
    lines.append("")
    lines.append(f"**前提**：{payload['premise']}")
    lines.append("")
    lines.append("## 标题候选")
    for title in payload["title_candidates"]:
        marker = "（已选）" if title == payload["selected_title"] else ""
        lines.append(f"- {title} {marker}")
    lines.append("")
    lines.append("## 叙事结构")
    for step in payload["narrative_outline"]:
        lines.append(f"- {step}")
    lines.append("")
    lines.append("## 分镜")
    for scene in payload["scenes"]:
        lines.append(f"### {scene['scene_id']}（{scene['order']}）— {scene['purpose']}")
        lines.append(f"- 时长目标：{scene['target_duration_ms']} ms")
        lines.append(f"- 旁白：{scene['narration']}")
        for text in scene.get("on_screen_text", []):
            lines.append(f"- 画面文字：{text}")
        claim_ids = ", ".join(scene.get("claim_ids", [])) or "（无）"
        lines.append(f"- 依据断言：{claim_ids}")
        lines.append(f"- 视觉类型：{scene['visual_kind']}")
        lines.append(f"- 画面简述：{scene['visual_brief']}")
        if scene.get("source_attribution"):
            lines.append(f"- 来源归属：{scene['source_attribution']}")
        lines.append("")
    lines.append("## 事实覆盖")
    for coverage in payload["fact_coverage"]:
        qualifiers = "、".join(coverage.get("qualifiers_present", [])) or "无"
        lines.append(
            f"- {coverage['claim_id']}：场景 {coverage.get('scene_ids', [])}；"
            f"限定词保留：{qualifiers}"
        )
    lines.append("")
    lines.append("## 完整旁白")
    lines.append(payload["narration_full"])
    return "\n".join(lines) + "\n"


def markdown_blob(store, payload: dict):
    """Store the rendered Markdown as a blob and return (BlobRef dict, text)."""
    text = render_markdown(payload)
    blob = store.blob(canonical_bytes({"markdown": text}), "text/markdown")
    return blob.model_dump(mode="json"), text
