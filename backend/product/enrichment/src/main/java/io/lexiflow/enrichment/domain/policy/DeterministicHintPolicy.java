package io.lexiflow.enrichment.domain.policy;

import io.lexiflow.enrichment.domain.model.HintSelectionResult;
import io.lexiflow.lexicon.domain.model.LexiconHintCandidate;
import java.util.ArrayList;
import java.util.List;
import java.util.Objects;

/** 根据公开词汇材料生成确定性提示，绝不调用模型或建立伪造的 pending 工作。 */
public final class DeterministicHintPolicy {
  /**
   * 在给定截止值下完成歧义判定、过滤和重叠选择。
   *
   * @param caption 含义：完整字幕文本。取值范围：非空对象，可为空字符串。
   * @param startOffset 含义：查询上下文起点。取值范围：0 至 endOffset 的 UTF-16 偏移。
   * @param endOffset 含义：查询上下文终点。取值范围：startOffset 至字幕长度。
   * @param requiredEndAfter 含义：新增区间起点。取值范围：startOffset 至 endOffset。
   * @param candidates 含义：已发布词库候选。取值范围：非空列表，可为空集合。
   * @param commonWordCutoff 含义：单词排名截止值。取值范围：1000、1500 或 2000。
   * @return 选择结果及歧义、重叠计数。
   */
  public HintSelectionResult evaluateSelection(
      String caption,
      int startOffset,
      int endOffset,
      int requiredEndAfter,
      List<LexiconHintCandidate> candidates,
      int commonWordCutoff) {
    Objects.requireNonNull(caption, "caption");
    Objects.requireNonNull(candidates, "candidates");
    if (commonWordCutoff != 1000 && commonWordCutoff != 1500 && commonWordCutoff != 2000)
      throw new IllegalArgumentException("commonWordCutoff is invalid");
    if (startOffset < 0
        || endOffset < startOffset
        || endOffset > caption.length()
        || requiredEndAfter < startOffset
        || requiredEndAfter > endOffset) {
      throw new IllegalArgumentException("caption range is invalid");
    }
    if (candidates.stream().anyMatch(Objects::isNull)) {
      return new HintSelectionResult(List.of(), 0, 0);
    }
    if (candidates.stream().map(LexiconHintCandidate::lexiconVersion).distinct().limit(2).count()
        > 1) {
      return new HintSelectionResult(List.of(), 0, 0);
    }

    var matches = new ArrayList<HintSelection.CandidateMatch>();
    for (var candidate : candidates) {
      for (var match : locate(caption, startOffset, endOffset, candidate)) {
        if (match.endOffset() > requiredEndAfter) matches.add(match);
      }
    }
    return HintSelection.select(matches, commonWordCutoff);
  }

  private static List<HintSelection.CandidateMatch> locate(
      String caption, int startOffset, int endOffset, LexiconHintCandidate candidate) {
    var matches = new ArrayList<HintSelection.CandidateMatch>();
    var displayable = PublishedCandidateEligibility.isDisplayable(candidate);
    var qualified = displayable ? candidate.finalGloss() : null;
    for (var occurrence :
        CandidateMatcher.locate(caption, startOffset, endOffset, candidate.normalizedForm())) {
      matches.add(
          new HintSelection.CandidateMatch(
              occurrence.startOffset(),
              occurrence.endOffset(),
              Long.toString(candidate.entryId()),
              qualified == null ? null : candidate.senseId().toString(),
              candidate.lexiconVersion(),
              qualified,
              candidate.priority(),
              candidate.normalizedForm(),
              candidate.bncRank(),
              candidate.normalizedForm().indexOf(' ') >= 0,
              candidate.frequencyRank()));
    }
    return matches;
  }
}
