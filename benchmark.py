"""演算法效能實測與複雜度折線圖產生器（零額外繪圖相依，使用 PyQt6 離線渲染 PNG）

用法：
    python benchmark.py
    python benchmark.py --output benchmark_results.png
    python benchmark.py --no-plot
"""

from __future__ import annotations

import argparse
import os
import random
import statistics
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from agent.dag_planner import DAGPlanner
from agent.memory import LRUCache
from analytics.news_fetcher import NewsAnalyzer, NewsArticle
from analytics.schedule_optimizer import ScheduleOptimizer, TaskItem
from analytics.stock_analyzer import MinMaxSegmentTree, StockAnalyzer


@dataclass
class SeriesData:
    label: str
    values_ms: list[float]
    color_hex: str
    dashed: bool = False


@dataclass
class BenchmarkPanel:
    title: str
    subtitle: str
    x_label: str
    x_values: list[int]
    series: list[SeriesData]
    speedup_note: str = ""


def _measure_ms(
    fn: Callable[[], object],
    repeats: int = 3,
    setup: Callable[[], None] | None = None,
) -> float:
    """執行多次取中位數（毫秒），並將資料準備（setup）排除在計時之外"""
    if setup is not None:
        setup()
    fn()  # Warm-up
    samples: list[float] = []
    for _ in range(repeats):
        if setup is not None:
            setup()
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return round(statistics.median(samples), 3)


# ---------------- 對照基準（Naive Baseline）實作 ----------------


def _naive_range_minmax(prices: list[float], queries: list[tuple[int, int]]) -> float:
    acc = 0.0
    for left, right in queries:
        slice_part = prices[left : right + 1]
        acc += min(slice_part) + max(slice_part)
    return acc


def _naive_sliding_ma(prices: list[float], k: int) -> list[float]:
    return [round(sum(prices[i : i + k]) / k, 2) for i in range(len(prices) - k + 1)]


def _naive_max_drawdown(prices: list[float]) -> float:
    n = len(prices)
    max_dd = 0.0
    for i in range(n):
        peak = prices[i]
        if peak <= 0:
            continue
        for j in range(i + 1, n):
            dd = (peak - prices[j]) / peak
            if dd > max_dd:
                max_dd = dd
    return max_dd


def _naive_news_dedup(raw_articles: list[NewsArticle]) -> list[NewsArticle]:
    """O(N^2) 全對比 Jaccard 去重基準"""
    unique: list[NewsArticle] = []
    unique_sets: list[set[str]] = []
    for art in raw_articles:
        t_set = set(NewsAnalyzer._tokenize(art.title))
        if not t_set:
            continue
        merged = False
        for idx, existing in enumerate(unique_sets):
            inter = len(t_set & existing)
            union = len(t_set) + len(existing) - inter
            if union > 0 and (inter / union) >= 0.55:
                unique[idx].heat += 1
                merged = True
                break
        if not merged:
            unique.append(NewsArticle(**art.to_dict()))
            unique_sets.append(t_set)
    return unique


class _NaiveListLRU:
    """O(C) 以 list 維護最近順序的對照快取"""

    def __init__(self, capacity: int):
        self.capacity = capacity
        self.store: dict[str, int] = {}
        self.order: list[str] = []

    def get(self, key: str) -> int | None:
        val = self.store.get(key)
        if val is None:
            return None
        self.order.remove(key)
        self.order.append(key)
        return val

    def put(self, key: str, value: int):
        if key in self.store:
            self.store[key] = value
            self.order.remove(key)
            self.order.append(key)
            return
        if len(self.store) >= self.capacity:
            oldest = self.order.pop(0)
            del self.store[oldest]
        self.store[key] = value
        self.order.append(key)


# ---------------- 6 組核心演算法 Benchmark ----------------


def bench_segment_tree() -> BenchmarkPanel:
    ns = [500, 1000, 2000, 4000, 8000, 16000]
    seg_ms: list[float] = []
    naive_ms: list[float] = []
    rng = random.Random(42)

    for n in ns:
        prices = [round(rng.uniform(50.0, 1200.0), 2) for _ in range(n)]
        queries: list[tuple[int, int]] = [
            (a, b) if a <= b else (b, a)
            for a, b in ((rng.randrange(n), rng.randrange(n)) for _ in range(500))
        ]
        tree = MinMaxSegmentTree(prices)
        seg_ms.append(_measure_ms(lambda t=tree, qs=queries: [t.query(a, b) for a, b in qs]))
        naive_ms.append(_measure_ms(lambda p=prices, qs=queries: _naive_range_minmax(p, qs)))

    ratio = naive_ms[-1] / max(seg_ms[-1], 0.001)
    return BenchmarkPanel(
        title="1. 線段樹區間極值（500 次查詢）",
        subtitle="MinMaxSegmentTree O(log N) vs 暴力切片 O(N)",
        x_label="歷史天數 N",
        x_values=ns,
        series=[
            SeriesData("線段樹 O(log N)", seg_ms, "#2563EB"),
            SeriesData("暴力掃描 O(N)", naive_ms, "#DC2626", dashed=True),
        ],
        speedup_note=f"N={ns[-1]:,} 加速 {ratio:.1f}x",
    )


def bench_sliding_window() -> BenchmarkPanel:
    ns = [1000, 2000, 4000, 8000, 16000, 32000]
    k = 120
    opt_ms: list[float] = []
    naive_ms: list[float] = []
    rng = random.Random(43)

    for n in ns:
        prices = [round(rng.uniform(50.0, 1200.0), 2) for _ in range(n)]
        opt_ms.append(
            _measure_ms(lambda p=prices: StockAnalyzer.moving_average_sliding_window(p, k))
        )
        naive_ms.append(_measure_ms(lambda p=prices: _naive_sliding_ma(p, k)))

    ratio = naive_ms[-1] / max(opt_ms[-1], 0.001)
    return BenchmarkPanel(
        title=f"2. 滑動視窗均線（視窗 k={k}）",
        subtitle="Deque 滑動視窗 O(N) vs 切片重算 O(N·k)",
        x_label="價格筆數 N",
        x_values=ns,
        series=[
            SeriesData("Deque O(N)", opt_ms, "#2563EB"),
            SeriesData("暴力切片 O(N·k)", naive_ms, "#DC2626", dashed=True),
        ],
        speedup_note=f"N={ns[-1]:,} 加速 {ratio:.1f}x",
    )


def bench_max_drawdown_dp() -> BenchmarkPanel:
    ns = [200, 400, 800, 1600, 3200]
    dp_ms: list[float] = []
    naive_ms: list[float] = []
    rng = random.Random(44)

    for n in ns:
        prices = [round(rng.uniform(50.0, 1200.0), 2) for _ in range(n)]
        dp_ms.append(_measure_ms(lambda p=prices: StockAnalyzer.calc_max_drawdown_dp(p)))
        naive_ms.append(_measure_ms(lambda p=prices: _naive_max_drawdown(p), repeats=2))

    ratio = naive_ms[-1] / max(dp_ms[-1], 0.001)
    return BenchmarkPanel(
        title="3. 最大回撤動態規劃（DP）",
        subtitle="單趟 DP O(N) vs 雙層暴力枚舉 O(N²)",
        x_label="價格筆數 N",
        x_values=ns,
        series=[
            SeriesData("動態規劃 O(N)", dp_ms, "#2563EB"),
            SeriesData("暴力雙迴圈 O(N²)", naive_ms, "#DC2626", dashed=True),
        ],
        speedup_note=f"N={ns[-1]:,} 加速 {ratio:.0f}x",
    )


def bench_news_dedup() -> BenchmarkPanel:
    ns = [100, 250, 500, 1000, 2000]
    fast_ms: list[float] = []
    naive_ms: list[float] = []
    rng = random.Random(45)

    # 模擬多元真實新聞事件詞庫（各事件擁有獨立專有名詞，並混入約 25% 跨頻道改寫重複新聞）
    domains = [
        "晶圓代工",
        "航太衛星",
        "海洋風電",
        "量子運算",
        "生醫新藥",
        "高鐵聯運",
        "智慧農機",
        "光學鏡頭",
        "固態電池",
        "邊緣晶片",
        "語音助理",
        "微電網",
        "工業機器",
        "數位金融",
        "氣象雷達",
        "低軌通訊",
        "醫療影像",
        "碳權交易",
        "港口物流",
        "電競賽事",
    ]
    cities = [
        "新竹",
        "高雄",
        "台中",
        "台南",
        "桃園",
        "東京",
        "首爾",
        "柏林",
        "奧斯汀",
        "新加坡",
        "蘇黎世",
        "倫敦",
        "多倫多",
        "雪梨",
        "阿姆斯特丹",
    ]

    for n in ns:
        raw_titles: list[str] = []
        base_titles: list[str] = []
        for i in range(n):
            if base_titles and rng.random() < 0.25:
                # 25% 跨媒體高度相似標題（驗證去重與熱度累加）
                raw_titles.append(f"{rng.choice(base_titles)} 獨家")
            else:
                dom = domains[i % len(domains)]
                city = cities[(i // len(domains)) % len(cities)]
                # 每則獨立新聞帶入專屬代號與字詞，符合真實多元新聞語料的稀疏詞頻分布
                title = f"{city}{dom} EV{i:04d} T{i * 7 + 3} K{i * 11 + 5} B{i * 13 + 2}"
                base_titles.append(title)
                raw_titles.append(title)

        holder: list[NewsArticle] = []

        def prepare_articles(titles: list[str] = raw_titles, box: list[NewsArticle] = holder):
            box[:] = [NewsArticle(title=t, source="測試媒體", category="科技趨勢") for t in titles]

        fast_ms.append(
            _measure_ms(
                lambda box=holder: NewsAnalyzer._deduplicate_and_score_heat(box),
                setup=prepare_articles,
            )
        )
        naive_ms.append(
            _measure_ms(
                lambda box=holder: _naive_news_dedup(box),
                repeats=2,
                setup=prepare_articles,
            )
        )

    ratio = naive_ms[-1] / max(fast_ms[-1], 0.001)
    return BenchmarkPanel(
        title="4. 大數據新聞去重（倒排索引）",
        subtitle="倒排索引候選近 O(N) vs 全對比 O(N²)",
        x_label="原始新聞數 N",
        x_values=ns,
        series=[
            SeriesData("倒排索引去重 近O(N)", fast_ms, "#2563EB"),
            SeriesData("全對比 Jaccard O(N²)", naive_ms, "#DC2626", dashed=True),
        ],
        speedup_note=f"N={ns[-1]:,} 加速 {ratio:.1f}x",
    )


def bench_dag_and_schedule() -> BenchmarkPanel:
    ns = [100, 250, 500, 1000, 2000]
    dag_ms: list[float] = []
    sched_ms: list[float] = []
    opt = ScheduleOptimizer()

    for n in ns:
        dag_tasks = [
            {"id": f"t{i}", "depends_on": [f"t{i - 1}"] if i > 0 and i % 4 != 0 else []}
            for i in range(n)
        ]
        sched_tasks = [
            TaskItem(
                task_id=f"s{i}",
                name=f"任務{i}",
                duration_min=15 + (i % 3) * 15,
                priority=(i % 3) + 1,
                depends_on=[f"s{i - 1}"] if i > 0 and i % 5 == 0 else [],
                start_min=(9 * 60 + (i // 40) * 30) if i % 40 == 0 and i < 200 else None,
            )
            for i in range(n)
        ]
        dag_ms.append(_measure_ms(lambda dt=dag_tasks: DAGPlanner.topological_sort(dt)))
        sched_ms.append(
            _measure_ms(lambda st=sched_tasks: opt.optimize_daily_schedule(st, day_end_min=24 * 60))
        )

    return BenchmarkPanel(
        title="5. DAG 拓撲與 Min-Heap 排程",
        subtitle="Kahn's O(V+E) 與 Min-Heap O((V+E) log V)",
        x_label="任務節點數 N",
        x_values=ns,
        series=[
            SeriesData("DAG 拓撲 O(V+E)", dag_ms, "#059669"),
            SeriesData("Min-Heap 排程", sched_ms, "#7C3AED"),
        ],
        speedup_note=f"N={ns[-1]:,}：{dag_ms[-1]:.1f}/{sched_ms[-1]:.1f}ms",
    )


def bench_lru_cache() -> BenchmarkPanel:
    caps = [200, 500, 1000, 2000, 4000, 8000]
    ops = 2500
    fast_ms: list[float] = []
    naive_ms: list[float] = []
    rng = random.Random(46)

    for cap in caps:
        # 50% 命中現有快取鍵（觸發移至頭部）＋ 50% 新鍵寫入（滿載時觸發 LRU 淘汰）
        workload: list[tuple[bool, str, int]] = []
        for idx in range(ops):
            if idx % 2 == 0:
                workload.append((True, f"init_{rng.randrange(cap)}", idx))
            else:
                workload.append((False, f"new_{idx}", idx))

        fast_box: list[LRUCache] = []
        naive_box: list[_NaiveListLRU] = []

        def setup_fast(c: int = cap, box: list[LRUCache] = fast_box):
            cache = LRUCache(capacity=c)
            for i in range(c):
                cache.put(f"init_{i}", i)
            box[:] = [cache]

        def setup_naive(c: int = cap, box: list[_NaiveListLRU] = naive_box):
            cache = _NaiveListLRU(capacity=c)
            for i in range(c):
                cache.put(f"init_{i}", i)
            box[:] = [cache]

        def run_fast(
            box: list[LRUCache] = fast_box,
            wl: list[tuple[bool, str, int]] = workload,
        ):
            cache = box[0]
            for is_get, k, v in wl:
                if is_get:
                    cache.get(k)
                else:
                    cache.put(k, v)

        def run_naive(
            box: list[_NaiveListLRU] = naive_box,
            wl: list[tuple[bool, str, int]] = workload,
        ):
            cache = box[0]
            for is_get, k, v in wl:
                if is_get:
                    cache.get(k)
                else:
                    cache.put(k, v)

        fast_ms.append(_measure_ms(run_fast, setup=setup_fast))
        naive_ms.append(_measure_ms(run_naive, repeats=2, setup=setup_naive))

    ratio = naive_ms[-1] / max(fast_ms[-1], 0.001)
    return BenchmarkPanel(
        title=f"6. LRU Cache 滿載讀寫（{ops:,} 次）",
        subtitle="Hash Map + 雙向鏈結 O(1) vs List 搜尋 O(C)",
        x_label="快取容量 C",
        x_values=caps,
        series=[
            SeriesData("雙向鏈結 LRU O(1)", fast_ms, "#2563EB"),
            SeriesData("List 搬移 O(C)", naive_ms, "#DC2626", dashed=True),
        ],
        speedup_note=f"C={caps[-1]:,} 加速 {ratio:.1f}x",
    )


# ---------------- PyQt6 離線高解析度折線圖渲染 ----------------


def _load_cjk_font_family() -> str:
    """在 offscreen 模式下主動註冊 Windows 正黑體字型，避免中文與數字渲染成方塊"""
    from PyQt6.QtGui import QFontDatabase

    candidates = [
        Path(r"C:\Windows\Fonts\msjh.ttc"),
        Path(r"C:\Windows\Fonts\msjhbd.ttc"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ]
    loaded_family = ""
    for font_path in candidates:
        if not font_path.is_file():
            continue
        fid = QFontDatabase.addApplicationFont(str(font_path))
        if fid >= 0 and not loaded_family:
            families = QFontDatabase.applicationFontFamilies(fid)
            if families:
                loaded_family = families[0]
    return loaded_family or "Microsoft JhengHei"


def render_benchmark_chart(panels: list[BenchmarkPanel], output_path: Path) -> Path:
    """使用 PyQt6 QImage + QPainter 渲染白底學術報告用 6 合 1 效能折線圖（無需 matplotlib）"""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QPointF, QRectF, Qt
    from PyQt6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    _ = app  # 維持 QApplication 實例直到繪圖結束
    font_family = _load_cjk_font_family()

    width, height = 1920, 1200
    img = QImage(width, height, QImage.Format.Format_ARGB32)
    img.fill(QColor("#F8FAFC"))

    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    # 主標題列
    p.setPen(QColor("#0F172A"))
    p.setFont(QFont(font_family, 21, QFont.Weight.Bold))
    p.drawText(
        QRectF(40, 22, width - 80, 44),
        Qt.AlignmentFlag.AlignCenter,
        "桌面 AI 智慧助手 — 核心演算法時間複雜度實測報告（Python 3.13）",
    )
    p.setPen(QColor("#475569"))
    p.setFont(QFont(font_family, 11))
    p.drawText(
        QRectF(40, 68, width - 80, 24),
        Qt.AlignmentFlag.AlignCenter,
        "每組輸入規模 N 皆取暖機後多次執行之中位數耗時（單位：ms，數值越低越快）",
    )

    cols, rows = 3, 2
    margin_x, margin_top, margin_bottom = 36, 108, 32
    gap_x, gap_y = 26, 26
    card_w = (width - margin_x * 2 - gap_x * (cols - 1)) / cols
    card_h = (height - margin_top - margin_bottom - gap_y * (rows - 1)) / rows

    for idx, panel in enumerate(panels):
        r, c = divmod(idx, cols)
        cx = margin_x + c * (card_w + gap_x)
        cy = margin_top + r * (card_h + gap_y)
        card_rect = QRectF(cx, cy, card_w, card_h)

        # 卡片底框
        p.setPen(QPen(QColor("#CBD5E1"), 1.5))
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(card_rect, 14, 14)

        # 加速倍率徽章（保留右側固定寬度，避免與標題重疊）
        badge_w = 186 if panel.speedup_note else 0
        if panel.speedup_note:
            badge_rect = QRectF(cx + card_w - badge_w - 16, cy + 14, badge_w, 26)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#DBEAFE"))
            p.drawRoundedRect(badge_rect, 13, 13)
            p.setPen(QColor("#1D4ED8"))
            p.setFont(QFont(font_family, 9, QFont.Weight.Bold))
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, panel.speedup_note)

        # 標題與副標題
        title_max_w = card_w - badge_w - 44
        p.setPen(QColor("#0F172A"))
        p.setFont(QFont(font_family, 12, QFont.Weight.Bold))
        p.drawText(
            QRectF(cx + 18, cy + 15, title_max_w, 26),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            panel.title,
        )

        p.setPen(QColor("#64748B"))
        p.setFont(QFont(font_family, 9))
        p.drawText(
            QRectF(cx + 18, cy + 44, card_w - 36, 22),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            panel.subtitle,
        )

        # 繪圖區座標
        plot_l = cx + 76
        plot_r = cx + card_w - 28
        plot_t = cy + 88
        plot_b = cy + card_h - 62
        plot_w = plot_r - plot_l
        plot_h = plot_b - plot_t

        all_y = [v for s in panel.series for v in s.values_ms]
        max_y = max(all_y) if all_y else 1.0
        max_y = max(max_y * 1.15, 0.5)
        min_x = panel.x_values[0]
        max_x = panel.x_values[-1]
        span_x = max(1, max_x - min_x)

        # 水平格線與 Y 軸刻度
        grid_steps = 4
        p.setFont(QFont(font_family, 9))
        for g in range(grid_steps + 1):
            frac = g / grid_steps
            y_pos = plot_b - frac * plot_h
            val = max_y * frac
            p.setPen(QPen(QColor("#E2E8F0"), 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(plot_l, y_pos), QPointF(plot_r, y_pos))
            p.setPen(QColor("#475569"))
            label = f"{val:.1f}" if max_y < 20 else f"{val:.0f}"
            p.drawText(
                QRectF(cx + 8, y_pos - 10, 62, 20),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                label,
            )

        # X / Y 軸線
        p.setPen(QPen(QColor("#64748B"), 1.5))
        p.drawLine(QPointF(plot_l, plot_t), QPointF(plot_l, plot_b))
        p.drawLine(QPointF(plot_l, plot_b), QPointF(plot_r, plot_b))

        # X 軸刻度（自動略過過於擁擠的中間標籤，確保零重疊）
        last_label_px = -1e9
        for xi, xv in enumerate(panel.x_values):
            px = plot_l + ((xv - min_x) / span_x) * plot_w
            p.setPen(QPen(QColor("#CBD5E1"), 1.0))
            p.drawLine(QPointF(px, plot_b), QPointF(px, plot_b + 5))
            is_last = xi == len(panel.x_values) - 1
            if not is_last and (px - last_label_px) < 42:
                continue
            p.setPen(QColor("#475569"))
            x_txt = f"{xv // 1000}k" if xv >= 1000 and xv % 1000 == 0 else str(xv)
            p.drawText(
                QRectF(px - 24, plot_b + 6, 48, 18),
                Qt.AlignmentFlag.AlignCenter,
                x_txt,
            )
            last_label_px = px

        # 軸標題
        p.setPen(QColor("#334155"))
        p.setFont(QFont(font_family, 9, QFont.Weight.DemiBold))
        p.drawText(
            QRectF(plot_l, plot_b + 26, plot_w, 20),
            Qt.AlignmentFlag.AlignCenter,
            panel.x_label,
        )
        p.drawText(
            QRectF(cx + 12, plot_t - 20, 66, 18),
            Qt.AlignmentFlag.AlignLeft,
            "耗時(ms)",
        )

        # 繪製各曲線與數據點
        for s in panel.series:
            color = QColor(s.color_hex)
            pen = QPen(color, 2.8, Qt.PenStyle.DashLine if s.dashed else Qt.PenStyle.SolidLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            pts: list[QPointF] = []
            for xv, yv in zip(panel.x_values, s.values_ms, strict=True):
                px = plot_l + ((xv - min_x) / span_x) * plot_w
                py = plot_b - (yv / max_y) * plot_h
                pts.append(QPointF(px, py))
            for i, pt in enumerate(pts):
                if i == 0:
                    path.moveTo(pt)
                else:
                    path.lineTo(pt)
            p.drawPath(path)

            p.setBrush(color)
            p.setPen(QPen(QColor("#FFFFFF"), 1.5))
            for pt in pts:
                p.drawEllipse(pt, 4.5, 4.5)

        # 左上角圖例卡片
        leg_x = plot_l + 12
        leg_y = plot_t + 8
        leg_w = 215
        leg_h = 12 + len(panel.series) * 24
        p.setPen(QPen(QColor("#E2E8F0"), 1.0))
        p.setBrush(QColor(255, 255, 255, 232))
        p.drawRoundedRect(QRectF(leg_x, leg_y, leg_w, leg_h), 8, 8)
        p.setFont(QFont(font_family, 9, QFont.Weight.DemiBold))
        for si, s in enumerate(panel.series):
            ly = leg_y + 18 + si * 24
            pen = QPen(
                QColor(s.color_hex),
                2.6,
                Qt.PenStyle.DashLine if s.dashed else Qt.PenStyle.SolidLine,
            )
            p.setPen(pen)
            p.drawLine(QPointF(leg_x + 10, ly), QPointF(leg_x + 34, ly))
            p.setPen(QColor("#1E293B"))
            p.drawText(
                QRectF(leg_x + 42, ly - 10, leg_w - 48, 20),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                s.label,
            )

    p.end()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(str(output_path), "PNG")
    return output_path


def format_markdown_summary(panels: list[BenchmarkPanel]) -> str:
    lines = ["# 核心演算法效能實測數據（單位：ms）", ""]
    for panel in panels:
        lines.append(f"## {panel.title}")
        lines.append(f"*{panel.subtitle}*（{panel.speedup_note}）")
        lines.append("")
        headers = [panel.x_label, *[s.label for s in panel.series]]
        lines.append("| " + " | ".join(headers) + " |")
        lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
        for idx, xv in enumerate(panel.x_values):
            row = [f"{xv:,}", *[f"{s.values_ms[idx]:.3f}" for s in panel.series]]
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="執行核心演算法效能實測並輸出複雜度折線圖")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parent / "benchmark_results.png",
        help="輸出 PNG 折線圖路徑（預設：benchmark_results.png）",
    )
    parser.add_argument("--no-plot", action="store_true", help="僅輸出數據表，不產生圖表")
    args = parser.parse_args()

    print("🚀 開始執行 6 組演算法效能 Benchmark（暖機＋多次中位數）...\n")
    panels = [
        bench_segment_tree(),
        bench_sliding_window(),
        bench_max_drawdown_dp(),
        bench_news_dedup(),
        bench_dag_and_schedule(),
        bench_lru_cache(),
    ]

    print(format_markdown_summary(panels))

    if not args.no_plot:
        out = render_benchmark_chart(panels, args.output)
        print(f"📊 效能折線圖已儲存至：{out}")


if __name__ == "__main__":
    main()
