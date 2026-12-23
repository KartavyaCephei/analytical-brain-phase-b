import {
  BaseEdge,
  EdgeLabelRenderer,
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  type ReactFlowInstance,
  getBezierPath,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useCallback, useMemo, useRef, useState } from "react";
import type { Schemas } from "../../../api/client";
import { ACCENT, GRID_LINE, LINE, RISK } from "./charts/chartTheme";
import { BOX_HEIGHT, BOX_WIDTH, layoutTables } from "./layout";

type Join = Schemas["ModelJoin"];

/* Colour tokens (--color-err, --color-faint, --color-terracotta); SVG strokes need the values. */
const SELECTED = ACCENT;

type TableNode = Node<{ name: string; connections: number }, "table">;
/** `slot` of `slots`: lines into the same table stack their words above each other. */
type ConnectionEdgeType = Edge<
  { join: Join; selected: boolean; slot: number; slots: number; onSelect: (id: string) => void },
  "connection"
>;


function TableBoxNode({ data }: NodeProps<TableNode>) {
  return (
    <div
      className="flex flex-col justify-center rounded-card border border-border-strong bg-surface px-3 shadow-sm"
      style={{ width: BOX_WIDTH, height: BOX_HEIGHT }}
    >
      <Handle id="in-left" type="target" position={Position.Left} isConnectable={false} className="size-1.5! border-0! bg-faint!" />
      <Handle id="in-right" type="target" position={Position.Right} isConnectable={false} className="size-1.5! border-0! bg-faint!" />
      <p className="truncate text-sm font-medium text-text">{data.name}</p>
      <p className="text-xs text-muted">{data.connections === 1 ? "1 connection" : `${String(data.connections)} connections`}</p>
      <Handle id="out-right" type="source" position={Position.Right} isConnectable={false} className="size-1.5! border-0! bg-faint!" />
      <Handle id="out-left" type="source" position={Position.Left} isConnectable={false} className="size-1.5! border-0! bg-faint!" />
    </div>
  );
}

function ConnectionEdge(props: EdgeProps<ConnectionEdgeType>) {
  const { id, data, sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, markerEnd } = props;
  const [path] = getBezierPath({ sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition });
  if (data === undefined) return null;
  const { join, selected, onSelect } = data;
  const key = keyLabel(join);
  // The key sits just after the line leaves its table: lines into a busy table never pile up.
  const labelX = sourceX + (targetX < sourceX ? -KEY_OFFSET : KEY_OFFSET);
  const labelY = sourceY;
  const risky = join.fan_out_risk;
  const stroke = selected ? SELECTED : risky ? RISK : LINE;
  return (
    <>
      <BaseEdge id={id} path={path} {...(markerEnd === undefined ? {} : { markerEnd })} style={{ stroke, strokeWidth: selected || risky ? 2 : 1.25 }} />
      {key !== "" && (
        <EdgeLabelRenderer>
          <button
            type="button"
            aria-pressed={selected}
            aria-label={`${join.from_name} → ${join.to_name} on ${key}`}
            onClick={() => {
              onSelect(join.id);
            }}
            className={`nodrag nopan pointer-events-auto absolute rounded-full border px-1.5 py-px font-mono text-[10px] leading-tight whitespace-nowrap ${
              selected ? "border-brand bg-brand-soft text-brand-text" : join.fan_out_risk ? "border-err-border bg-err-bg text-err" : "border-border bg-surface text-text-2 hover:bg-hover"
            }`}
            style={{ transform: `translate(-50%, -50%) translate(${String(labelX)}px, ${String(labelY)}px)` }}
          >
            {key}
          </button>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

const KEY_OFFSET = 70;

/** "empId" when both sides use the same name, else "asmId → empId". */
function keyLabel(join: Join): string {
  const from = join.from_columns;
  const to = join.to_columns;
  if (from.length === 0) return "";
  const same = from.length === to.length && from.every((c, i) => c.toLowerCase() === (to[i] ?? "").toLowerCase());
  return same ? from.join(" + ") : `${from.join(" + ")} → ${to.join(" + ")}`;
}

const nodeTypes = { table: TableBoxNode };
const edgeTypes = { connection: ConnectionEdge };

type JoinsDiagramProps = {
  joins: readonly Join[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** The table the user clicked; null once they move on to a line or the whole view. */
  onSelectTable: (datasetId: string | null) => void;
};

/** Tables as boxes, connections as lines labelled in words; risky ones red (spec Tab 4). */
export function JoinsDiagram({ joins, selectedId, onSelect, onSelectTable }: JoinsDiagramProps) {
  const flow = useRef<ReactFlowInstance<TableNode, ConnectionEdgeType> | null>(null);
  const [focused, setFocused] = useState<string>();
  /* Choosing a line brings both of its tables into view. */
  const selectJoin = useCallback(
    (id: string) => {
      onSelect(id);
      const link = joins.find((j) => j.id === id);
      if (!link) return;
      setFocused(undefined);
      onSelectTable(null);
      void flow.current?.fitView({
        nodes: [{ id: link.from_dataset_id }, { id: link.to_dataset_id }],
        padding: 0.18,
        maxZoom: 1.12,
        duration: 350,
      });
    },
    [joins, onSelect, onSelectTable],
  );
  const centre = (node: TableNode, zoom: number) => {
    setFocused(node.id);
    onSelectTable(node.id);
    void flow.current?.setCenter(node.position.x + BOX_WIDTH / 2, node.position.y + BOX_HEIGHT / 2, { zoom, duration: 320 });
  };
  const boxes = useMemo(() => {
    const names = new Map<string, string>();
    for (const j of joins) {
      names.set(j.from_dataset_id, j.from_name);
      names.set(j.to_dataset_id, j.to_name);
    }
    return layoutTables(
      [...names].map(([id, name]) => ({ id, name })),
      joins.map((j) => ({ from: j.from_dataset_id, to: j.to_dataset_id })),
    );
  }, [joins]);

  const nodes = useMemo<TableNode[]>(() => {
    const count = new Map<string, number>();
    for (const j of joins) {
      count.set(j.from_dataset_id, (count.get(j.from_dataset_id) ?? 0) + 1);
      count.set(j.to_dataset_id, (count.get(j.to_dataset_id) ?? 0) + 1);
    }
    return boxes.map((b) => ({
      id: b.id,
      type: "table",
      className: focused === b.id ? "rounded-card ring-2 ring-brand" : "",
      position: { x: b.x, y: b.y },
      data: { name: b.name, connections: count.get(b.id) ?? 0 },
      ariaLabel: `${b.name}, ${String(count.get(b.id) ?? 0)} connections`,
      connectable: false,
    }));
  }, [joins, boxes, focused]);

  const edges = useMemo<ConnectionEdgeType[]>(() => {
    // Lines into the same table, top source first, get the slots for their words.
    const y = new Map(boxes.map((b) => [b.id, b.y]));
    const x = new Map(boxes.map((b) => [b.id, b.x]));
    const goesLeft = (j: Join) => (x.get(j.to_dataset_id) ?? 0) < (x.get(j.from_dataset_id) ?? 0);
    const into = new Map<string, Join[]>();
    for (const j of joins) into.set(j.to_dataset_id, [...(into.get(j.to_dataset_id) ?? []), j]);
    for (const list of into.values()) {
      list.sort((a, b) => (y.get(a.from_dataset_id) ?? 0) - (y.get(b.from_dataset_id) ?? 0) || a.id.localeCompare(b.id));
    }
    return joins.map((j) => {
      const siblings = into.get(j.to_dataset_id) ?? [j];
      return {
        id: j.id,
        type: "connection",
        source: j.from_dataset_id,
        target: j.to_dataset_id,
        // A line leaves the side that faces the table it goes into.
        ...(goesLeft(j) ? { sourceHandle: "out-left", targetHandle: "in-right" } : { sourceHandle: "out-right", targetHandle: "in-left" }),
        ariaLabel: `${j.from_name} → ${j.to_name}`,
        zIndex: j.fan_out_risk || j.id === selectedId ? 1 : 0,
        data: { join: j, selected: j.id === selectedId, slot: siblings.indexOf(j), slots: siblings.length, onSelect: selectJoin },
      };
    });
  }, [joins, boxes, selectedId, selectJoin]);

  return (
    <figure
      aria-label={`How your tables connect: ${String(nodes.length)} tables, ${String(edges.length)} connections`}
      className="h-[540px] w-full overflow-hidden rounded-card border border-border bg-subtle"
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodesConnectable={false}
        nodesDraggable={false}
        edgesReconnectable={false}
        deleteKeyCode={null}
        fitView
        fitViewOptions={{ padding: 0.12 }}
        minZoom={0.05}
        maxZoom={1.5}
        proOptions={{ hideAttribution: true }}
        zoomOnDoubleClick={false}
        onInit={(instance) => {
          flow.current = instance;
        }}
        onNodeClick={(_, node) => {
          centre(node, 1);
        }}
        onNodeDoubleClick={(_, node) => {
          centre(node, 1.25);
        }}
        onEdgeClick={(_, edge) => {
          selectJoin(edge.id);
        }}
      >
        <Background gap={16} color={GRID_LINE} />
        <Controls
          showInteractive={false}
          onFitView={() => {
            setFocused(undefined);
            onSelectTable(null);
          }}
        />
      </ReactFlow>
    </figure>
  );
}
