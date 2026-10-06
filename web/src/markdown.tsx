import type { ReactNode } from "react";

/**
 * 轻量 markdown 渲染——只覆盖本助手实际会输出的语法。
 *
 * 为什么不用现成库：4B 小模型的答案里出现的只有 **粗体**、*斜体*、`代码`、
 * ``` 围栏、# 标题、- / 1. 列表这几种；引一个 markdown 依赖再加消毒层，
 * 换来的能力用不到几成。这里直接产出 React 节点（不走 innerHTML），无注入面。
 *
 * 边界（有意不做）：表格、图片、链接、嵌套列表。流式过程中的未闭合 ** 会
 * 先按字面显示，闭合后自动变粗——与主流聊天 UI 一致。
 */

const INLINE = /(\*\*([^*\n]+)\*\*)|(`([^`\n]+)`)|(\*([^*\n]+)\*)/g;

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  let k = 0;
  let m: RegExpExecArray | null;
  INLINE.lastIndex = 0;
  while ((m = INLINE.exec(text)) !== null) {
    if (m.index > last) nodes.push(text.slice(last, m.index));
    if (m[2] !== undefined) {
      nodes.push(<strong key={`${keyPrefix}b${k++}`}>{m[2]}</strong>);
    } else if (m[4] !== undefined) {
      nodes.push(<code key={`${keyPrefix}c${k++}`}>{m[4]}</code>);
    } else if (m[6] !== undefined) {
      nodes.push(<em key={`${keyPrefix}i${k++}`}>{m[6]}</em>);
    }
    last = m.index + m[0].length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

const FENCE = /^\s*```/;
const HEADING = /^(#{1,6})\s+(.*)$/;
const BULLET = /^\s*[-*]\s+(.*)$/;
const ORDERED = /^\s*(\d+)[.、)]\s+(.*)$/;

export function renderMarkdown(text: string): ReactNode {
  const lines = String(text ?? "").replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let key = 0;

  while (i < lines.length) {
    const line = lines[i];

    // ``` 围栏代码块
    if (FENCE.test(line)) {
      const body: string[] = [];
      i += 1;
      while (i < lines.length && !FENCE.test(lines[i])) {
        body.push(lines[i]);
        i += 1;
      }
      i += 1; // 吃掉收尾的 ```
      blocks.push(
        <pre className="md-pre" key={`f${key++}`}>
          <code>{body.join("\n")}</code>
        </pre>,
      );
      continue;
    }

    // 标题（统一映射为加粗小标题，避免气泡里出现超大字号）
    const heading = line.match(HEADING);
    if (heading) {
      blocks.push(
        <p className="md-heading" key={`h${key++}`}>
          {renderInline(heading[2].trim(), `h${key}`)}
        </p>,
      );
      i += 1;
      continue;
    }

    // 无序列表
    if (BULLET.test(line)) {
      const items: string[] = [];
      while (i < lines.length && BULLET.test(lines[i])) {
        items.push(lines[i].match(BULLET)![1]);
        i += 1;
      }
      blocks.push(
        <ul className="md-list" key={`u${key++}`}>
          {items.map((item, j) => (
            <li key={j}>{renderInline(item, `u${key}-${j}`)}</li>
          ))}
        </ul>,
      );
      continue;
    }

    // 有序列表
    if (ORDERED.test(line)) {
      const items: string[] = [];
      while (i < lines.length && ORDERED.test(lines[i])) {
        items.push(lines[i].match(ORDERED)![2]);
        i += 1;
      }
      blocks.push(
        <ol className="md-list" key={`o${key++}`}>
          {items.map((item, j) => (
            <li key={j}>{renderInline(item, `o${key}-${j}`)}</li>
          ))}
        </ol>,
      );
      continue;
    }

    // 空行 = 段落间隔；连续普通行归入同一段落（保留换行由 pre-wrap 处理）
    if (!line.trim()) {
      i += 1;
      continue;
    }
    const para: string[] = [];
    while (
      i < lines.length && lines[i].trim() &&
      !FENCE.test(lines[i]) && !HEADING.test(lines[i]) &&
      !BULLET.test(lines[i]) && !ORDERED.test(lines[i])
    ) {
      para.push(lines[i]);
      i += 1;
    }
    blocks.push(
      <p key={`p${key++}`}>{renderInline(para.join("\n"), `p${key}`)}</p>,
    );
  }

  return <>{blocks}</>;
}
