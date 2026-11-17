# Weizhena `research-deep` Skill 中文翻译稿

来源：[Weizhena/Deep-Research-skills](https://github.com/Weizhena/Deep-Research-skills/blob/master/skills/research-codex-zh/research-deep/SKILL.md)

> 本文件是中文审阅译稿，不改变原 skill 的运行行为。命令名、变量名、文件名和代码保持原样。

```yaml
---
name: research-deep
description: 读取研究大纲，为每个条目启动独立 agent 进行深度研究。关闭任务输出。
---
```

# Research Deep：深度研究

## 触发方式

`/research-deep`

## 工作流

### 第 1 步：自动定位大纲

在当前工作目录中查找 `*/outline.yaml`，读取其中的条目列表和执行配置，包括 `items_per_agent`。

### 第 2 步：检查是否可以续跑

- 检查 `output_dir` 中已经完成的 JSON 文件；
- 跳过已经完成的条目。

### 第 3 步：批量执行

- 按批次执行；开始下一个批次前需要用户批准；
- 每个 agent 负责 `items_per_agent` 个条目；
- 在后台并行启动 `web-search-agent`，关闭任务输出。

**参数获取：**

- `{topic}`：`outline.yaml` 中的 `topic` 字段；
- `{item_name}`：条目的名称字段；
- `{item_related_info}`：该条目的完整 YAML 内容，包括名称、类别、描述等；
- `{output_dir}`：`execution.output_dir`，默认值为 `./results`；
- `{fields_path}`：`{topic}/fields.yaml` 的绝对路径；
- `{output_path}`：`{output_dir}/{item_name_slug}.json` 的路径。`item_name_slug` 的生成方式是把空格替换为下划线，并删除特殊字符。

**硬性约束：**下面的提示词必须严格复现，只允许替换 `{xxx}` 变量，不能修改结构或措辞。

**提示词模板：**

```python
prompt = f"""## Task
Research {item_related_info}, output structured JSON to {output_path}

## Field Definitions
Read {fields_path} to get all field definitions

## Output Requirements
1. Output JSON according to fields defined in fields.yaml
2. Mark uncertain field values with [uncertain]
3. Add uncertain array at the end of JSON, listing all uncertain field names
4. All field values must be in English

## Output Path
{output_path}

## Validation
After completing JSON output, run validation script to ensure complete field coverage:
python ~/.codex/skills/research/validate_json.py -f {fields_path} -j {output_path}
Task is complete only after validation passes.
"""
```

**一次性示例**（假设研究 GitHub Copilot）：

```text
## Task
Research name: GitHub Copilot
category: International Product
description: Developed by Microsoft/GitHub, first mainstream AI coding assistant, ~40% market share, output structured JSON to {project_dir}/results/GitHub_Copilot.json

## Field Definitions
Read {project_dir}/fields.yaml to get all field definitions

## Output Requirements
1. Output JSON according to fields defined in fields.yaml
2. Mark uncertain field values with [uncertain]
3. Add uncertain array at the end of JSON, listing all uncertain field names
4. All field values must be in English

## Output Path
{project_dir}/results/GitHub_Copilot.json

## Validation
After completing JSON output, run validation script to ensure complete field coverage:
python ~/.codex/skills/research/validate_json.py -f {fields_path} -j {output_path}
Task is complete only after validation passes.
```

### 第 4 步：等待和监控

- 等待当前批次完成；
- 启动下一个批次；
- 展示进度。

### 第 5 步：汇总报告

全部完成后输出：

- 完成数量；
- 失败条目数量，以及被标记为不确定的条目；
- 输出目录。

## Agent 配置

- 后台执行：是；
- 任务输出：关闭。agent 完成后会写入明确的输出文件；
- 支持续跑：是。
