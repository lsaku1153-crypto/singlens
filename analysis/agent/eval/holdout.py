"""真实歌曲 holdout：10 条只跑 live 的问题。

报告来源
--------
库里一条真实的 E 模式歌曲（原唱参考，280 秒、43 句、438 个音、45 行歌词），
导出时做了**匿名化**：

- 歌词文本替换成"测试歌词第 N 句"；练习卡/问题片段里的自由文本改写成通用描述；
- 去掉 LLM 点评（`comments` / `coach_struct`）和 `practice_plan`；
- **数字、时序、句级分数、节拍、问题片段、练习卡结构全部保留**。

这样既能验"真实报告形状"，又不用把受版权保护的歌词提交进仓库。
它不是 60 条 golden set 的扩展：这里的期望事实来自这一条真实报告，
跑一次就够；`--suite holdout` 不会覆盖 `AGENT_EVAL.md`。
"""
from __future__ import annotations

import json
import os

from analysis.agent.eval.cases import c

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
FIXTURE = os.path.join(_ROOT, "tests", "fixtures", "report_holdout_song.json")


def load_report() -> dict:
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


# 期望值来自这条真实报告：
#   总评 75.9 / 音准 80.7 / 节奏 64.7；最差第 3 句（0.0，00:35），
#   最好第 22 句（97.8，02:44）；踩中率 55.9%，最差小节 04:11；
#   问题片段最重的是第 18–20 个音（中位 160.5）。
CASES = [
    c("holdout_overview", "这次唱得怎么样？", ["get_report_overview"],
      facts=("音准",), answer=""),
    c("holdout_worst", "哪一句最差？", ["list_phrases"],
      facts=("第 3 句",), answer=""),
    c("holdout_phrase", "第 3 句怎么唱？", ["get_phrase"],
      facts=("第 3 句",), answer=""),
    # 问题里同时给了"第7句"和歌词：模型直接 get_phrase(7) 也是合理路径。
    c("holdout_lyrics", "「测试歌词第7句」那句怎么唱？",
      chains=[["search_lyrics"], ["get_phrase"]],
      facts=("第 7 句",), answer=""),
    c("holdout_beat", "节奏哪里不稳？", ["get_beat_diagnosis"],
      facts=("55.9",), answer=""),
    c("holdout_practice", "那我现在练什么？", ["get_practice_card"],
      facts=(), answer=""),
    c("holdout_problems", "哪几个音最需要改？", ["get_report_overview"],
      facts=("第 18–20 个音",), answer=""),
    c("holdout_best", "哪一句最好？", ["list_phrases"],
      facts=("第 22 句",), answer=""),
    c("holdout_missing", "第 99 句呢？", ["get_phrase"],
      facts=("第 99 句",), forbid=("100 分",), answer=""),
    c("holdout_general", "什么是混声？", [], max_tools=1,
      facts=(), answer=""),
]
