# 18 道公开 PR 的配对明细

[报告](README.md) · [抽样协议](protocol.md) · [文件标签](selection.json)

## 每题实际首包

每格按 **新版词法 / 完整混合** 排列。已入库与目标两列用文件数。首位命中记 1，未命中记 0。前三和全包计正确文件数，返回计所有可见实现文件。时间从新建 Node 客户端至显示文本就绪，单位为毫秒。每项目第一题包括读取器的首次请求。上下文为含固定引导语的首包 UTF-8 字节数。

| PR | 已入库 | 目标 | 首位 | 前三 | 全包 | 返回 | 首轮 ms | 反序复测 ms | 上下文 B |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| [pytest #14903](https://github.com/pytest-dev/pytest/pull/14903) | 2 | 2 | 1 / 1 | 1 / 1 | 1 / 1 | 6 / 6 | 460 / 20923 | 383 / 2877 | 1124 / 1148 |
| [pytest #14811](https://github.com/pytest-dev/pytest/pull/14811) | 2 | 2 | 1 / 1 | 1 / 1 | 1 / 2 | 6 / 6 | 1268 / 3655 | 410 / 2582 | 2307 / 2376 |
| [pytest #14915](https://github.com/pytest-dev/pytest/pull/14915) | 2 | 2 | 0 / 0 | 1 / 1 | 1 / 1 | 2 / 2 | 384 / 2730 | 408 / 2664 | 613 / 647 |
| [pytest #14567](https://github.com/pytest-dev/pytest/pull/14567) | 3 | 3 | 1 / 1 | 2 / 2 | 3 / 3 | 6 / 6 | 402 / 2647 | 402 / 2616 | 2211 / 2231 |
| [pytest #14523](https://github.com/pytest-dev/pytest/pull/14523) | 3 | 8 | 0 / 0 | 1 / 1 | 3 / 3 | 6 / 6 | 377 / 2653 | 385 / 2520 | 2230 / 2252 |
| [pytest #14774](https://github.com/pytest-dev/pytest/pull/14774) | 2 | 2 | 1 / 1 | 1 / 1 | 1 / 2 | 6 / 6 | 455 / 2670 | 396 / 2566 | 2226 / 2622 |
| [matplotlib #32437](https://github.com/matplotlib/matplotlib/pull/32437) | 3 | 3 | 1 / 1 | 3 / 3 | 3 / 3 | 6 / 6 | 675 / 28240 | 1140 / 5546 | 2022 / 2036 |
| [matplotlib #32124](https://github.com/matplotlib/matplotlib/pull/32124) | 2 | 2 | 0 / 1 | 1 / 2 | 1 / 2 | 6 / 6 | 1325 / 3739 | 1805 / 4440 | 1870 / 1698 |
| [matplotlib #31975](https://github.com/matplotlib/matplotlib/pull/31975) | 3 | 3 | 1 / 1 | 2 / 2 | 2 / 2 | 6 / 6 | 1196 / 4226 | 722 / 3978 | 2208 / 2231 |
| [matplotlib #32120](https://github.com/matplotlib/matplotlib/pull/32120) | 4 | 4 | 0 / 1 | 1 / 1 | 1 / 1 | 6 / 6 | 1066 / 4224 | 624 / 4412 | 1940 / 2124 |
| [matplotlib #32529](https://github.com/matplotlib/matplotlib/pull/32529) | 2 | 2 | 0 / 0 | 0 / 0 | 0 / 0 | 6 / 6 | 589 / 3934 | 750 / 4125 | 1311 / 1306 |
| [matplotlib #32635](https://github.com/matplotlib/matplotlib/pull/32635) | 2 | 2 | 1 / 1 | 1 / 1 | 2 / 2 | 6 / 6 | 1045 / 3597 | 708 / 3821 | 2088 / 2500 |
| [sklearn #35679](https://github.com/scikit-learn/scikit-learn/pull/35679) | 2 | 2 | 1 / 1 | 1 / 1 | 1 / 1 | 6 / 6 | 840 / 28141 | 1241 / 3999 | 2551 / 2548 |
| [sklearn #35050](https://github.com/scikit-learn/scikit-learn/pull/35050) | 2 | 2 | 1 / 1 | 1 / 1 | 2 / 2 | 6 / 6 | 1795 / 4550 | 1025 / 7792 | 2682 / 2435 |
| [sklearn #34659](https://github.com/scikit-learn/scikit-learn/pull/34659) | 2 | 2 | 1 / 1 | 1 / 1 | 1 / 1 | 6 / 6 | 817 / 4165 | 872 / 5111 | 2288 / 2130 |
| [sklearn #34681](https://github.com/scikit-learn/scikit-learn/pull/34681) | 3 | 3 | 1 / 1 | 2 / 2 | 2 / 2 | 6 / 6 | 1268 / 3431 | 764 / 5371 | 2887 / 2911 |
| [sklearn #35253](https://github.com/scikit-learn/scikit-learn/pull/35253) | 1 | 2 | 0 / 0 | 0 / 0 | 1 / 1 | 6 / 6 | 756 / 3857 | 766 / 4362 | 2056 / 2240 |
| [sklearn #35261](https://github.com/scikit-learn/scikit-learn/pull/35261) | 2 | 2 | 1 / 1 | 1 / 1 | 1 / 1 | 6 / 6 | 760 / 3656 | 765 / 4664 | 1897 / 2245 |

## 入口变化

以 PR 的实现文件路径为标签。下表列出词法的命中、切换到完整混合后的得失，以及未入库目标。最后一列中，起点树中不存在的路径也计入总目标。全部可见项顺序在 [结果](results.json) 中。

| 题号 | 词法命中 | 混合新增 | 混合失去 | 未入库 |
|---|---|---|---|---|
| pytest-01 | `src/_pytest/_code/code.py` | — | — | — |
| pytest-02 | `src/_pytest/config/__init__.py` | `src/_pytest/deprecated.py` | — | — |
| pytest-03 | `src/_pytest/logging.py` | — | — | — |
| pytest-04 | `src/_pytest/fixtures.py`、`src/_pytest/python.py`、`src/_pytest/deprecated.py` | — | — | — |
| pytest-05 | `src/_pytest/assertion/util.py`、`src/_pytest/assertion/__init__.py`、`src/_pytest/assertion/truncate.py` | — | — | `src/_pytest/assertion/_compare_any.py`、`src/_pytest/assertion/_compare_mapping.py`、`src/_pytest/assertion/_compare_sequence.py`、`src/_pytest/assertion/_typing.py`、`src/_pytest/assertion/compare_text.py` |
| pytest-06 | `src/_pytest/fixtures.py` | `src/_pytest/deprecated.py` | — | — |
| matplotlib-01 | `lib/matplotlib/figure.py`、`lib/matplotlib/axes/_base.py`、`lib/matplotlib/pyplot.py` | — | — | — |
| matplotlib-02 | `lib/matplotlib/pyplot.py` | `lib/matplotlib/figure.py` | — | — |
| matplotlib-03 | `lib/matplotlib/backends/_backend_pdf_ps.py`、`lib/matplotlib/backends/backend_pdf.py` | — | — | — |
| matplotlib-04 | `lib/matplotlib/text.py` | — | — | — |
| matplotlib-05 | — | — | — | — |
| matplotlib-06 | `lib/matplotlib/axes/_axes.py`、`lib/matplotlib/cbook.py` | — | — | — |
| sklearn-01 | `sklearn/preprocessing/_function_transformer.py` | — | — | — |
| sklearn-02 | `sklearn/linear_model/_glm/glm.py`、`sklearn/linear_model/_linear_loss.py` | — | — | — |
| sklearn-03 | `sklearn/linear_model/_logistic.py` | — | — | — |
| sklearn-04 | `sklearn/linear_model/_glm/_newton_solver.py`、`sklearn/linear_model/_linear_loss.py` | — | — | — |
| sklearn-05 | `sklearn/metrics/cluster/_supervised.py` | — | — | `sklearn/metrics/cluster/__init__.py` |
| sklearn-06 | `sklearn/manifold/_mds.py` | — | — | — |

## 独立贡献的逐层核对

每个比较只改变一个条件。变动写作新增数和失去数，计量单位为不同的「题号、文件」对。胜平负则按每题命中数变化计算。父块层在同一来源去重后计文件，首包层还经过本地融合与预算筛选。各行之间不能相加。

| 层级 | 变化条件 | 首位变动 | 前三变动 | 全部变动 | 全部净增 | 命中数胜 / 平 / 负 |
|---|---|---:|---:|---:|---:|---:|
| 父块 | 加入向量，无 BGE | +5 −0 | +9 −4 | +6 −1 | +5 | 4 / 13 / 1 |
| 父块 | 加入向量，有 BGE | +2 −1 | +5 −1 | +5 −2 | +3 | 4 / 12 / 2 |
| 父块 | 加入 BGE，仅 BM25 | +6 −6 | +9 −2 | +4 −2 | +2 | 4 / 12 / 2 |
| 父块 | 加入 BGE，双路 | +4 −8 | +11 −5 | +4 −4 | +0 | 4 / 11 / 3 |
| 首包 | 加入向量，无 BGE | +2 −1 | +1 −2 | +2 −1 | +1 | 1 / 16 / 1 |
| 首包 | 加入向量，有 BGE | +0 −0 | +0 −0 | +3 −1 | +2 | 3 / 14 / 1 |
| 首包 | 加入 BGE，仅 BM25 | +2 −0 | +1 −2 | +0 −2 | -2 | 0 / 16 / 2 |
| 首包 | 加入 BGE，双路 | +1 −0 | +1 −1 | +2 −3 | -1 | 2 / 14 / 2 |

### 从候选到实际显示

原始候选和融合池均截前 20 个子块，再按文件去重。向量独有按原始向量前 20 中命中、且 Atlas BM25 前 20 没有命中的文件计数。后两列按 S、S+B、R、R+B 顺序列出命中数。S 指 Atlas BM25，R 指加入向量后用 RRF 融合，B 指 BGE。首包列还经过相同的本地词法融合。

| 题号 | BM25 | 向量 | 向量独有 | RRF | 父块 S / S+B / R / R+B | 首包 S / S+B / R / R+B |
|---|---:|---:|---:|---:|---:|---:|
| pytest-01 | 1 | 1 | 0 | 1 | 1 / 1 / 1 / 1 | 1 / 1 / 1 / 1 |
| pytest-02 | 1 | 2 | 1 | 2 | 1 / 1 / 1 / 2 | 1 / 1 / 1 / 2 |
| pytest-03 | 1 | 0 | 0 | 1 | 0 / 1 / 0 / 1 | 1 / 1 / 1 / 1 |
| pytest-04 | 3 | 3 | 0 | 3 | 2 / 3 / 3 / 3 | 3 / 3 / 3 / 3 |
| pytest-05 | 3 | 3 | 0 | 3 | 0 / 1 / 2 / 1 | 3 / 2 / 3 / 3 |
| pytest-06 | 1 | 2 | 1 | 2 | 1 / 1 / 1 / 2 | 1 / 1 / 1 / 2 |
| matplotlib-01 | 3 | 3 | 0 | 3 | 3 / 3 / 3 / 3 | 3 / 3 / 3 / 3 |
| matplotlib-02 | 2 | 1 | 0 | 2 | 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 |
| matplotlib-03 | 3 | 3 | 0 | 3 | 3 / 3 / 3 / 3 | 3 / 3 / 3 / 2 |
| matplotlib-04 | 4 | 3 | 0 | 4 | 1 / 1 / 3 / 1 | 1 / 1 / 3 / 1 |
| matplotlib-05 | 1 | 2 | 1 | 2 | 0 / 0 / 1 / 2 | 0 / 0 / 0 / 0 |
| matplotlib-06 | 2 | 2 | 0 | 2 | 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 |
| sklearn-01 | 2 | 1 | 0 | 2 | 2 / 1 / 1 / 1 | 2 / 1 / 1 / 1 |
| sklearn-02 | 2 | 2 | 0 | 2 | 2 / 2 / 2 / 2 | 2 / 2 / 2 / 2 |
| sklearn-03 | 2 | 1 | 0 | 1 | 1 / 2 / 1 / 1 | 1 / 1 / 1 / 1 |
| sklearn-04 | 3 | 3 | 0 | 3 | 3 / 3 / 3 / 3 | 2 / 2 / 2 / 2 |
| sklearn-05 | 1 | 1 | 0 | 1 | 1 / 0 / 1 / 1 | 1 / 1 / 1 / 1 |
| sklearn-06 | 1 | 1 | 0 | 1 | 1 / 1 / 1 / 0 | 1 / 1 / 1 / 1 |
