import { Ionicons } from "@expo/vector-icons";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { colors, font, radius, spacing } from "@/theme";

import { itemRoute, sentenceSources } from "../../news/newsView";

/**
 * 기사의 근거 이름들("학교 공연 · 분리수거"). 없으면 빈 문자열.
 * @param {{ item: { source_ids?: string[] } }} article
 * @param {{ id: string, label: string }[]} sources
 * @returns {string}
 */
function evidenceOf(article, sources) {
  return sentenceSources(article.item, sources)
    .map((s) => s.label)
    .join(" · ");
}

/**
 * 기사 한 편을 눌러서 갈 곳이 있으면 Pressable 로, 없으면 View 로 감싼다. children 은 눌러서 갈 수 있는지(boolean)를 받아 그린다.
 * @param {{ article: object, sources: object[], onOpenItem: (route: string) => void, children: (tappable: boolean) => import("react").ReactNode }} props
 * @returns {import("react").ReactElement}
 */
function Tappable({ article, sources, onOpenItem, children }) {
  const route = itemRoute(article.item, sources);
  if (!route) return <View>{children(false)}</View>;
  const evidence = evidenceOf(article, sources);
  return (
    <Pressable
      onPress={() => onOpenItem(route)}
      accessibilityRole="button"
      accessibilityLabel={`${article.headline}${article.body ? `. ${article.body}` : ""}${evidence ? `. 근거: ${evidence}` : ""}. 일정에서 확인하기`}
    >
      {children(true)}
    </Pressable>
  );
}

/**
 * 메인 기사: 이번 주 가장 큰 소식 하나. 헤드라인을 크게, 본문과 근거를 아래에 둔다.
 * @param {{ article: { headline: string, body: string, category: string | null, item: object }, sources: object[], onOpenItem: (route: string) => void }} props
 * @returns {import("react").ReactElement}
 */
export function LeadArticle({ article, sources, onOpenItem }) {
  const evidence = evidenceOf(article, sources);
  return (
    <Tappable article={article} sources={sources} onOpenItem={onOpenItem}>
      {(tappable) => (
        <View style={styles.lead}>
          <View style={styles.kickerRow}>
            <Ionicons name="newspaper-outline" size={16} color={colors.accent} />
            <Text style={styles.kicker}>이번 주 주요 소식{article.category ? ` · ${article.category}` : ""}</Text>
          </View>
          <View style={styles.headRow}>
            <Text style={styles.leadHeadline} accessibilityRole="header">
              {article.headline}
            </Text>
            {tappable ? <Ionicons name="chevron-forward" size={18} color={colors.accent} /> : null}
          </View>
          {article.body ? <Text style={styles.leadBody}>{article.body}</Text> : null}
          {evidence ? <Text style={styles.evidence}>근거: {evidence}</Text> : null}
        </View>
      )}
    </Tappable>
  );
}

/**
 * 단신 목록: 작은 소식들. 메인보다 작게, 구분선으로 나눈다.
 * @param {{ briefs: { headline: string, body: string, category: string | null, item: object }[], sources: object[], onOpenItem: (route: string) => void }} props
 * @returns {import("react").ReactElement | null}
 */
export function BriefList({ briefs, sources, onOpenItem }) {
  if (briefs.length === 0) return null;
  return (
    <View style={styles.briefs}>
      <Text style={styles.sectionLabel} accessibilityRole="header">
        이번 주 소식
      </Text>
      {briefs.map((article, i) => {
        const evidence = evidenceOf(article, sources);
        return (
          <Tappable key={`${i}-${article.headline}`} article={article} sources={sources} onOpenItem={onOpenItem}>
            {(tappable) => (
              <View style={[styles.brief, i > 0 ? styles.briefBorder : null]}>
                <View style={styles.headRow}>
                  <View style={styles.briefText}>
                    {article.category ? <Text style={styles.briefCategory}>{article.category}</Text> : null}
                    <Text style={styles.briefHeadline}>{article.headline}</Text>
                    {article.body ? <Text style={styles.briefBody}>{article.body}</Text> : null}
                    {evidence ? <Text style={styles.evidence}>근거: {evidence}</Text> : null}
                  </View>
                  {tappable ? <Ionicons name="chevron-forward" size={16} color={colors.accent} /> : null}
                </View>
              </View>
            )}
          </Tappable>
        );
      })}
    </View>
  );
}

const styles = StyleSheet.create({
  lead: {
    gap: spacing.sm,
    padding: spacing.lg,
    borderRadius: radius.card,
    backgroundColor: colors.honeySoft,
    minHeight: 44,
  },
  kickerRow: { flexDirection: "row", alignItems: "center", gap: spacing.xs },
  kicker: { ...font.caption, color: colors.accent, fontFamily: font.bodyStrong.fontFamily },
  headRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  leadHeadline: { ...font.h1, flex: 1, color: colors.text },
  leadBody: { ...font.body, color: colors.textSub },
  evidence: { ...font.tab, color: colors.textMuted },
  briefs: { gap: spacing.xs },
  sectionLabel: { ...font.caption, color: colors.textMuted, fontFamily: font.bodyStrong.fontFamily },
  brief: { paddingVertical: spacing.md, minHeight: 44, justifyContent: "center" },
  briefBorder: { borderTopWidth: 1, borderTopColor: colors.divider },
  briefText: { flex: 1, gap: spacing.xs },
  briefCategory: { ...font.tab, color: colors.accent },
  briefHeadline: { ...font.cardTitle, color: colors.text },
  briefBody: { ...font.body, color: colors.textSub },
});
