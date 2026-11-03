import { Ionicons } from "@expo/vector-icons";
import { useFocusEffect, useRouter } from "expo-router";
import { useCallback, useState } from "react";
import { Alert, Pressable, ScrollView, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { colors, font, radius, spacing } from "@/theme";

import { RECOMMENDED_NAMES } from "../mock";
import { deleteItem, listItems, saveItem } from "../api";
import DailyHeader from "../components/DailyHeader";
import { ALL_DAYS, buildItem, itemDescription } from "../logic";
import { useDailyScope } from "../scope";

/**
 * 내 항목 편집: 매일 챙기는 일 목록(고치기·지우기), 직접 만들기, 추천 항목을 눌러 바로 추가.
 * 추가·수정 화면에서 돌아오면 다시 읽는다.
 */
export default function DailyEditScreen() {
  const router = useRouter();
  const scope = useDailyScope();
  const [items, setItems] = useState([]);

  useFocusEffect(
    useCallback(() => {
      let alive = true;
      listItems(scope).then((list) => alive && setItems(list));
      return () => {
        alive = false;
      };
    }, [scope]),
  );

  const leave = () => (router.canGoBack() ? router.back() : router.replace("/schedule/daily-check"));

  const confirmDelete = (item) => {
    Alert.alert("이 항목을 지울까요?", item.name, [
      { text: "취소", style: "cancel" },
      {
        text: "지우기",
        style: "destructive",
        onPress: async () => {
          await deleteItem(scope, item.id);
          setItems((prev) => prev.filter((x) => x.id !== item.id));
        },
      },
    ]);
  };

  // 추천 항목은 한 번 체크·매일·가족에게 보이기로 추가한다. 같은 이름이 이미 있으면 또 넣지 않는다.
  const addRecommended = async (name) => {
    if (items.some((x) => x.name === name)) return;
    const saved = await saveItem(
      scope,
      buildItem({ name, type: "check", days: ALL_DAYS, alarm: false, shareWithFamily: true }),
    );
    setItems((prev) => [...prev, saved]);
  };

  return (
    <SafeAreaView style={styles.safe} edges={["top"]}>
      <DailyHeader
        title="내 항목 편집"
        backLabel="뒤로"
        onBack={leave}
        right={
          <Pressable onPress={leave} style={styles.doneButton} accessibilityRole="button" accessibilityLabel="편집 끝내기">
            <Text style={styles.doneText}>완료</Text>
          </Pressable>
        }
      />
      <ScrollView contentContainerStyle={styles.content} showsVerticalScrollIndicator={false}>
        <Text style={styles.sectionLabel}>{`매일 챙기는 일 · ${items.length}개`}</Text>

        {items.map((item) => (
          <View key={item.id} style={styles.row}>
            <View style={styles.text}>
              <Text style={styles.name}>{item.name}</Text>
              <Text style={styles.sub}>{itemDescription(item)}</Text>
            </View>
            <Pressable
              onPress={() => router.push({ pathname: "/schedule/daily-item", params: { id: item.id } })}
              style={styles.iconButton}
              accessibilityRole="button"
              accessibilityLabel={`${item.name} 수정`}
            >
              <Ionicons name="create-outline" size={20} color={colors.text} />
            </Pressable>
            <Pressable
              onPress={() => confirmDelete(item)}
              style={styles.iconButton}
              accessibilityRole="button"
              accessibilityLabel={`${item.name} 삭제`}
            >
              <Ionicons name="trash-outline" size={20} color={colors.danger} />
            </Pressable>
          </View>
        ))}

        <Pressable
          onPress={() => router.push("/schedule/daily-item")}
          style={styles.addButton}
          accessibilityRole="button"
          accessibilityLabel="직접 만들기"
        >
          <Text style={styles.addText}>+ 직접 만들기</Text>
        </Pressable>

        <Text style={[styles.sectionLabel, styles.recommendLabel]}>추천 항목 · 눌러서 바로 추가</Text>
        <View style={styles.chips}>
          {RECOMMENDED_NAMES.map((name) => (
            <Pressable
              key={name}
              onPress={() => addRecommended(name)}
              style={styles.chip}
              accessibilityRole="button"
              accessibilityLabel={`${name} 추가`}
            >
              <Text style={styles.chipText}>{`+ ${name}`}</Text>
            </Pressable>
          ))}
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.background },
  content: { padding: spacing.xl, gap: 10, paddingBottom: spacing.xxl },
  sectionLabel: { ...font.caption, fontSize: 14, fontWeight: "700", color: colors.textSub, marginBottom: 4 },
  recommendLabel: { marginTop: 12 },
  row: {
    minHeight: 64,
    paddingLeft: 12,
    paddingRight: 4,
    borderRadius: radius.button,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
  },
  text: { flex: 1, gap: 0 },
  name: { ...font.cardTitle, color: colors.text },
  sub: { ...font.caption, color: colors.textSub },
  iconButton: { width: 44, height: 44, alignItems: "center", justifyContent: "center", borderRadius: 22 },
  addButton: {
    height: 56,
    borderRadius: radius.button,
    borderWidth: 1.5,
    borderStyle: "dashed",
    borderColor: colors.placeholder,
    alignItems: "center",
    justifyContent: "center",
    marginTop: 4,
  },
  addText: { fontSize: 16, fontWeight: "500", color: colors.textSub },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: {
    minHeight: 44,
    paddingHorizontal: 16,
    borderRadius: 22,
    borderWidth: 1,
    borderColor: colors.border,
    backgroundColor: colors.card,
    justifyContent: "center",
  },
  chipText: { fontSize: 15, color: colors.text },
  doneButton: { minHeight: 44, justifyContent: "center", paddingHorizontal: 12 },
  doneText: { fontSize: 16, fontWeight: "700", color: colors.text },
});
