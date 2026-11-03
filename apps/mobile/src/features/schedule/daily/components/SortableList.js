import { PanResponder, StyleSheet, View } from "react-native";
import { useRef, useState } from "react";

import { colors } from "@/theme";

import { dragTargetIndex, shiftOffset } from "../logic";

/**
 * 손잡이를 잡고 끌어서 순서를 바꾸는 세로 목록. 줄 높이(rowHeight)와 간격(gap)은 고정이다.
 * - 끄는 줄은 손가락을 따라 움직이고 그림자를 얹는다. 다른 줄은 놓일 자리만큼 비켜 준다.
 * - 놓으면 onReorder(from, to) 를 한 번 부른다. 자리가 안 바뀌었으면 부르지 않는다.
 * - 끄는 동안 onDragActive(true) 를 부르고, 부모는 스크롤을 잠근다(scrollEnabled).
 * 손잡이(DragHandle)는 renderRow 의 handle 인자로 넘어온다. 손잡이 말고는 반응하지 않는다.
 * @param {{ data: { id: string }[], rowHeight: number, gap: number,
 *   renderRow: (item: object, index: number, handle: import("react").ReactNode) => import("react").ReactNode,
 *   onReorder: (from: number, to: number) => void, onDragActive?: (active: boolean) => void,
 *   handleLabel?: (item: object) => string }} props
 */
export default function SortableList({ data, rowHeight, gap, renderRow, onReorder, onDragActive, handleLabel }) {
  const stride = rowHeight + gap;
  const [drag, setDrag] = useState(null); // { index, dy, to }
  const dragRef = useRef(null);
  // 손잡이 콜백은 끌기 시작 때의 값을 쓰므로, 최신 값은 매 렌더마다 ref 에 둔다.
  const latest = useRef({});
  latest.current = { count: data.length, stride, onReorder, onDragActive };

  const setBoth = (next) => {
    dragRef.current = next;
    setDrag(next);
  };
  const begin = (index) => {
    setBoth({ index, dy: 0, to: index });
    latest.current.onDragActive?.(true);
  };
  const move = (dy) => {
    const current = dragRef.current;
    if (!current) return;
    const to = dragTargetIndex(current.index, dy, latest.current.stride, latest.current.count);
    setBoth({ ...current, dy, to });
  };
  const end = () => {
    const current = dragRef.current;
    setBoth(null);
    latest.current.onDragActive?.(false);
    if (current && current.to !== current.index) latest.current.onReorder(current.index, current.to);
  };

  return (
    <View>
      {data.map((item, index) => {
        const dragging = drag?.index === index;
        const offset = dragging ? drag.dy : drag ? shiftOffset(index, drag.index, drag.to, stride) : 0;
        return (
          <View
            key={item.id}
            style={[
              styles.slot,
              { height: rowHeight, marginBottom: gap, transform: [{ translateY: offset }] },
              dragging && styles.lifted,
            ]}
          >
            {renderRow(
              item,
              index,
              <DragHandle
                label={handleLabel ? handleLabel(item) : "항목"}
                onStart={() => begin(index)}
                onMove={move}
                onEnd={end}
              />,
            )}
          </View>
        );
      })}
    </View>
  );
}

/**
 * 줄 왼쪽의 점 여섯 개 손잡이. 잡고 끄는 동안의 움직임을 부모(SortableList)에 넘긴다.
 * 캡처 단계에서 잡아, 끄는 동안 바깥 스크롤이 가로채지 못하게 한다.
 */
export function DragHandle({ label, onStart, onMove, onEnd }) {
  const cb = useRef({});
  cb.current = { onStart, onMove, onEnd };
  const [responder] = useState(() =>
    PanResponder.create({
      onStartShouldSetPanResponder: () => true,
      onStartShouldSetPanResponderCapture: () => true,
      onMoveShouldSetPanResponder: () => true,
      onMoveShouldSetPanResponderCapture: () => true,
      onPanResponderTerminationRequest: () => false,
      onPanResponderGrant: () => cb.current.onStart(),
      onPanResponderMove: (_, gesture) => cb.current.onMove(gesture.dy),
      onPanResponderRelease: () => cb.current.onEnd(),
      onPanResponderTerminate: () => cb.current.onEnd(),
    }),
  );

  return (
    <View
      {...responder.panHandlers}
      accessible
      accessibilityRole="button"
      accessibilityLabel={`${label} 순서 바꾸기. 손잡이를 끌어서 옮겨요`}
      style={styles.handle}
    >
      {[0, 1, 2].map((row) => (
        <View key={row} style={styles.dotRow}>
          <View style={styles.dot} />
          <View style={styles.dot} />
        </View>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  slot: { zIndex: 0 },
  lifted: {
    zIndex: 10,
    elevation: 6,
    shadowColor: colors.text,
    shadowOpacity: 0.15,
    shadowRadius: 10,
    shadowOffset: { width: 0, height: 6 },
  },
  handle: {
    width: 44,
    height: 44,
    alignItems: "center",
    justifyContent: "center",
    gap: 4,
  },
  dotRow: { flexDirection: "row", gap: 4 },
  dot: { width: 4, height: 4, borderRadius: 2, backgroundColor: colors.placeholder },
});
