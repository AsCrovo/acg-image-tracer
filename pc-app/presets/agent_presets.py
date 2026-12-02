"""Built-in and custom Orca agent prompt templates with placeholder rendering."""

from __future__ import annotations

from dataclasses import dataclass

BUILTIN_PRESETS: dict[str, tuple[str, str]] = {
    "full_organize": (
        "全量核对 + 安全归类 + 整理报告（推荐）",
        """你现在接手的是「二次元批量图片溯源」的后期整理与复核任务。

## 1. 上下文文件位置
- 完整结果清单：`{{manifest_path}}`
- 疑似/未命中队列：`{{unmatched_path}}`
- 默认输出根目录：`{{output_dir}}`
- 安全归档命令行工具：`python "{{pc_cli_path}}" apply-plan --manifest "<最终JSON路径>" --output "{{output_dir}}" --mode {{organize_mode}}`

## 2. 请你执行的任务
1. 读取 `{{manifest_path}}`：
   - 核对所有 `tier == "AMBIGUOUS"` 的图片（结合本地图片实际内容与各引擎候选链接），判断出最可信的出处、画师与作品名，将其升级修正为 `MATCHED` 或保留待确认。
   - 对于 `tier == "UNMATCHED"` 的少量疑难图片（列在 `{{unmatched_path}}` 中），请直接看图识别角色/画师签名 OCR，或调用 `python "{{server_cli_path}}" "<图片路径>" --deep` / 联网检索补充来源。
2. 统一画师名与作品/IP 名称规范（避免同一作品出现中英文混杂导致建出重复子目录），把最终修订后的结果写入 `{{output_dir}}\\final_plan.json`。
3. **务必调用确定性归档工具执行文件分类与文档生成**（不要自己手写散装 move 脚本以免误覆盖）：
   ```powershell
   python "{{pc_cli_path}}" apply-plan --manifest "{{output_dir}}\\final_plan.json" --output "{{output_dir}}" --mode {{organize_mode}}
   ```
4. 完成后向我简要汇报：已确认来源数量、仍未找到的图片清单、以及最终报告路径。""",
    ),
    "deep_investigate_unmatched": (
        "仅对未命中图片二次视觉深挖",
        """批量自动识图已完成大部分常规图，现在仍有部分疑难图片未能锁定来源，需要你介入二次查找：

- 待查找清单：`{{unmatched_path}}`
- 完整上下文：`{{manifest_path}}`

## 任务步骤
1. 遍历 `{{unmatched_path}}` 中的每张图片，直接读取图片内容识别角色、画风特征、角落画师水印/签名或台词文字。
2. 如需调用自建 AI 深度识图核心，可运行：
   `python "{{server_cli_path}}" "<图片路径>" --deep`
3. 整理一份清晰的中文考据报告写入 `{{output_dir}}\\疑难图二次查找报告.md`，列出每张图的推测角色、画师线索、最可能的原帖链接，以及未找到图片的归档建议。""",
    ),
    "report_only_review": (
        "仅整理归类文档（绝对不动原文件）",
        """请读取本次批量图片溯源清单 `{{manifest_path}}`，**不要移动或复制任何原图片文件**，仅完成以下文档整理工作：

1. 核查 `AMBIGUOUS` 与 `MATCHED` 条目，补齐或润色中文作品名、角色名、画师 ID。
2. 按「已找到来源 / 疑似待确认 / 本地 AI 生成图 / 未找到」四类生成一份排版精美的分类导航文档：`{{output_dir}}\\精选整理文档.md`。
3. 如需再次刷新标准化汇总，可执行：
   `python "{{pc_cli_path}}" apply-plan --manifest "{{manifest_path}}" --output "{{output_dir}}" --mode report_only`""",
    ),
}


@dataclass(slots=True)
class PresetTemplate:
    key: str
    title: str
    template: str


def list_all_presets(custom_presets: dict[str, str] | None = None) -> list[PresetTemplate]:
    items = [PresetTemplate(key=k, title=v[0], template=v[1]) for k, v in BUILTIN_PRESETS.items()]
    for name, body in (custom_presets or {}).items():
        items.append(PresetTemplate(key=f"custom:{name}", title=f"★ 自定义: {name}", template=body))
    return items


def render_prompt_template(
    template: str,
    *,
    manifest_path: str,
    unmatched_path: str,
    output_dir: str,
    pc_cli_path: str,
    server_cli_path: str,
    organize_mode: str,
) -> str:
    replacements = {
        "{{manifest_path}}": manifest_path,
        "{{unmatched_path}}": unmatched_path,
        "{{output_dir}}": output_dir,
        "{{bundle_dir}}": output_dir,
        "{{pc_cli_path}}": pc_cli_path,
        "{{server_cli_path}}": server_cli_path,
        "{{organize_mode}}": organize_mode,
    }
    rendered = template
    for k, v in replacements.items():
        rendered = rendered.replace(k, v)
    return rendered
