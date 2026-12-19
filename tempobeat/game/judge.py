"""Judgement and scoring logic for TempoBeat.

純狀態機與判定邏輯，與畫面渲染、音訊 I/O 完全分離，方便直接執行單元測試。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Sequence

from tempobeat.shared.chart import Note
from tempobeat.shared.events import HitEvent, SoundLabel

# 判定時間窗口（單位：秒，見 DESIGN.md §2.3）
PERFECT_WINDOW: float = 0.060  # ±60ms 內為 PERFECT
GOOD_WINDOW: float = 0.120     # ±120ms 內為 GOOD，超過則忽略或 MISS
# 預留音訊特徵窗口（60–90ms）＋分類推論＋Queue 傳遞延遲的上限（DESIGN.md §3.2），
# 僅延後 MISS 的宣告時間，不改變 ±60ms / ±120ms 判定窗口本身
MISS_GRACE: float = 0.150
FLOAT_EPSILON: float = 1e-9    # 吸收 IEEE 754 浮點數減法誤差（1 奈秒），避免壓線誤判

# 計分常數（見 DESIGN.md §10，由角色 C 決定）
SCORE_PERFECT: int = 1000
SCORE_GOOD: int = 600
COMBO_MILESTONE_STEP: int = 50  # 每累積 50 Combo 觸發一次提示音旗標


class JudgementType(str, Enum):
    PERFECT = "PERFECT"  # 時間與類型皆精準命中
    GOOD = "GOOD"        # 類型正確，時間在 ±60ms ~ ±120ms 之間
    WRONG = "WRONG"      # 時間在窗口內，但拍手/敲擊類型打錯
    MISS = "MISS"        # 超過 +120ms 未打擊而漏掉
    IGNORE = "IGNORE"    # 窗口外空打或 reject 雜訊（不扣分、不消耗音符）


class TimingOffsetHint(str, Enum):
    EARLY = "EARLY"  # 搶拍（delta < 0）
    LATE = "LATE"    # 拖拍（delta > 0）
    NONE = "NONE"


@dataclass(frozen=True)
class JudgeOutcome:
    """單次打擊或超時漏拍的判定結果，供 UI 顯示動畫與結算統計。"""

    judgement: JudgementType
    note_index: int | None
    note: Note | None
    delta: float | None  # hit_song_time - note.time（秒）；負值代表搶拍
    timing_hint: TimingOffsetHint
    score_added: int
    combo: int
    reached_combo_milestone: bool  # 是否剛好達成 50、100、150... 連擊


@dataclass
class ScoreTracker:
    """累計分數、連擊數、各類型命中率與平均時間偏差（DESIGN.md §2.4）。"""

    score: int = 0
    combo: int = 0
    max_combo: int = 0
    perfect_count: int = 0
    good_count: int = 0
    wrong_count: int = 0
    miss_count: int = 0

    clap_total: int = 0
    clap_hits: int = 0
    knock_total: int = 0
    knock_hits: int = 0

    hit_deltas: list[float] = field(default_factory=list)

    def record_judgement(
        self,
        judgement: JudgementType,
        note: Note | None = None,
        delta: float | None = None,
    ) -> tuple[int, bool]:
        """更新計分板並回傳 (本次得分, 是否達成 50 Combo 里程碑)。"""
        if judgement == JudgementType.IGNORE:
            return 0, False

        # 累計該類型音符的總數（供結算畫面計算各自命中率）
        if note is not None:
            if note.label == SoundLabel.CLAP:
                self.clap_total += 1
            elif note.label == SoundLabel.KNOCK:
                self.knock_total += 1

        # 命中（PERFECT 或 GOOD）：增加 Combo 與分數
        if judgement in (JudgementType.PERFECT, JudgementType.GOOD):
            self.combo += 1
            if self.combo > self.max_combo:
                self.max_combo = self.combo

            if note is not None:
                if note.label == SoundLabel.CLAP:
                    self.clap_hits += 1
                elif note.label == SoundLabel.KNOCK:
                    self.knock_hits += 1

            if delta is not None:
                self.hit_deltas.append(delta)

            if judgement == JudgementType.PERFECT:
                self.perfect_count += 1
                base = SCORE_PERFECT
            else:
                self.good_count += 1
                base = SCORE_GOOD

            # 連擊加成：每 10 Combo 增加 10% 分數，最高 +50%
            multiplier = 1.0 + min(self.combo // 10, 5) * 0.1
            score_added = int(round(base * multiplier))
            self.score += score_added

            reached_milestone = (
                self.combo > 0 and self.combo % COMBO_MILESTONE_STEP == 0
            )
            return score_added, reached_milestone

        # WRONG 或 MISS：Combo 歸零
        self.combo = 0
        if judgement == JudgementType.WRONG:
            self.wrong_count += 1
        elif judgement == JudgementType.MISS:
            self.miss_count += 1
        return 0, False

    @property
    def clap_accuracy(self) -> float:
        """拍手命中率（0.0 ~ 1.0）。"""
        return self.clap_hits / self.clap_total if self.clap_total > 0 else 0.0

    @property
    def knock_accuracy(self) -> float:
        """敲擊命中率（0.0 ~ 1.0）。"""
        return self.knock_hits / self.knock_total if self.knock_total > 0 else 0.0

    @property
    def mean_delta_ms(self) -> float:
        """命中音符的平均時間偏差（毫秒；正值代表平均 LATE，負值代表平均 EARLY）。"""
        if not self.hit_deltas:
            return 0.0
        return (sum(self.hit_deltas) / len(self.hit_deltas)) * 1000.0


class JudgeEngine:
    """管理所有音符的判定狀態、比對打擊事件與自動超時漏拍。"""

    def __init__(self, notes: Sequence[Note]) -> None:
        self.notes: tuple[Note, ...] = tuple(notes)
        self.judged: list[bool] = [False] * len(self.notes)
        self.tracker = ScoreTracker()
        self._pending_misses: list[JudgeOutcome] = []

    def _mark_missed_before(self, cutoff_song_time: float) -> list[JudgeOutcome]:
        """將所有 note.time + GOOD_WINDOW + FLOAT_EPSILON < cutoff_song_time 的未判定音符記為 MISS。"""
        missed_outcomes: list[JudgeOutcome] = []
        for idx, note in enumerate(self.notes):
            if self.judged[idx]:
                continue
            if note.time + GOOD_WINDOW + FLOAT_EPSILON < cutoff_song_time:
                self.judged[idx] = True
                self.tracker.record_judgement(
                    judgement=JudgementType.MISS,
                    note=note,
                    delta=None,
                )
                missed_outcomes.append(
                    JudgeOutcome(
                        judgement=JudgementType.MISS,
                        note_index=idx,
                        note=note,
                        delta=None,
                        timing_hint=TimingOffsetHint.NONE,
                        score_added=0,
                        combo=0,
                        reached_combo_milestone=False,
                    )
                )
        return missed_outcomes

    def judge_hit(
        self,
        event: HitEvent,
        song_start: float,
        audio_offset: float,
    ) -> JudgeOutcome:
        """依 DESIGN.md §2.3 規則判定一筆 HitEvent。

        對非 reject 事件，配對音符前會先把 note.time + GOOD_WINDOW + FLOAT_EPSILON < hit_song_time
        且尚未判定的音符記為 MISS（不套用 MISS_GRACE，因事件依時間順序到達，這些音符已不可能被打到），
        避免漏打後馬上命中下一個音符時 Combo 與 max_combo 計算錯亂。
        本方法仍只回傳本次打擊的 JudgeOutcome；上述先行結算的 MISS 會計入 tracker，
        並暫存至下一次 update_misses() 一併回傳（每個 MISS 僅回傳與計次一次）。
        """
        # 1. reject 標籤（說話、雜訊）不參與判定
        if event.label == SoundLabel.REJECT:
            return JudgeOutcome(
                judgement=JudgementType.IGNORE,
                note_index=None,
                note=None,
                delta=None,
                timing_hint=TimingOffsetHint.NONE,
                score_added=0,
                combo=self.tracker.combo,
                reached_combo_milestone=False,
            )

        # 2. 換算打擊在歌曲時間軸上的位置
        hit_song_time = event.t - song_start - audio_offset

        # 3. 先將早於本次打擊且已超過判定窗口的未判定音符記為 MISS（不套用 MISS_GRACE），
        #    並暫存待下一次 update_misses() 回傳給上層顯示
        self._pending_misses.extend(self._mark_missed_before(hit_song_time))

        # 4. 尋找尚未判定且在 ±120ms 內時間最接近的音符（加上 FLOAT_EPSILON 防止邊界浮點誤差）
        best_idx: int | None = None
        best_abs_delta: float = float("inf")
        best_delta: float = 0.0

        for idx, note in enumerate(self.notes):
            if self.judged[idx]:
                continue
            delta = hit_song_time - note.time
            abs_delta = abs(delta)
            if abs_delta <= GOOD_WINDOW + FLOAT_EPSILON and abs_delta < best_abs_delta:
                best_abs_delta = abs_delta
                best_delta = delta
                best_idx = idx

        # 5. 窗口內沒有對應音符 -> 忽略（空打不扣分）
        if best_idx is None:
            return JudgeOutcome(
                judgement=JudgementType.IGNORE,
                note_index=None,
                note=None,
                delta=None,
                timing_hint=TimingOffsetHint.NONE,
                score_added=0,
                combo=self.tracker.combo,
                reached_combo_milestone=False,
            )

        # 6. 消耗該音符並決定判定等級
        target_note = self.notes[best_idx]
        self.judged[best_idx] = True

        if target_note.label != event.label:
            judgement = JudgementType.WRONG
            hint = TimingOffsetHint.NONE
        elif best_abs_delta <= PERFECT_WINDOW + FLOAT_EPSILON:
            judgement = JudgementType.PERFECT
            hint = TimingOffsetHint.NONE
        else:
            judgement = JudgementType.GOOD
            hint = (
                TimingOffsetHint.EARLY
                if best_delta < 0
                else TimingOffsetHint.LATE
            )

        score_added, milestone = self.tracker.record_judgement(
            judgement=judgement,
            note=target_note,
            delta=best_delta if judgement in (JudgementType.PERFECT, JudgementType.GOOD) else None,
        )

        return JudgeOutcome(
            judgement=judgement,
            note_index=best_idx,
            note=target_note,
            delta=best_delta,
            timing_hint=hint,
            score_added=score_added,
            combo=self.tracker.combo,
            reached_combo_milestone=milestone,
        )

    def update_misses(
        self,
        current_song_time: float,
        audio_offset: float = 0.0,
        miss_grace: float = MISS_GRACE,
    ) -> list[JudgeOutcome]:
        """檢查所有超過 (note.time + GOOD_WINDOW) 仍未擊中的音符，標記為 MISS。

        比對基準為 (current_song_time - audio_offset - miss_grace)，
        並預留分類＋Queue 延遲（MISS_GRACE）。若有在 judge_hit() 中提前結算的 MISS，
        會先置於回傳清單前端、再接上本次新超時的 MISS 並清空暫存，確保每個 MISS 只回傳一次。
        """
        effective_time = current_song_time - audio_offset - miss_grace
        missed_outcomes = self._pending_misses
        self._pending_misses = []
        missed_outcomes.extend(self._mark_missed_before(effective_time))
        return missed_outcomes

    @property
    def is_finished(self) -> bool:
        """所有音符皆已判定完成時回傳 True。"""
        return all(self.judged)