import type * as Y from "yjs";
import {
  CELL_COMMENTS_MAP,
  MAX_CELL_COMMENTS,
  MAX_COMMENT_BODY_LENGTH,
  SPREADSHEET_LOCAL_ORIGIN,
  type SpreadsheetCellComment,
  type SpreadsheetEditHistoryActor,
  type SpreadsheetRealtimeRange,
} from "./yjsWorkbook-types";
import {
  cellCommentKey,
  cellKey,
  cellKeysFromRanges,
  isPlainObject,
  normalizeRange,
  numericOrNull,
  parseCellCommentKey,
  parseCellKey,
  uniqueEditEventId,
} from "./yjsWorkbookPrimitives";

export function addSpreadsheetCellComment(
  document: Y.Doc,
  selection: SpreadsheetRealtimeRange | null,
  actor: SpreadsheetEditHistoryActor,
  body: string,
  options: { createdAt?: Date; origin?: string } = {},
): SpreadsheetCellComment | null {
  const normalized = normalizeRange(selection);
  const commentBody = body.trim().slice(0, MAX_COMMENT_BODY_LENGTH);
  if (!normalized || !commentBody) return null;

  const comments = document.getMap<unknown>(CELL_COMMENTS_MAP);
  const key = cellKey(
    normalized.sheetId,
    normalized.startRow,
    normalized.startColumn,
  );
  const comment: SpreadsheetCellComment = {
    id: uniqueEditEventId(),
    sheetId: normalized.sheetId,
    row: normalized.startRow,
    column: normalized.startColumn,
    userId: actor.userId,
    userName: actor.name,
    body: commentBody,
    mentions: mentionsFromCommentBody(commentBody),
    createdAt: (options.createdAt ?? new Date()).toISOString(),
  };
  document.transact(() => {
    comments.set(cellCommentKey(comment), comment);
    const overflow =
      spreadsheetCellCommentsForKey(comments, key).length - MAX_CELL_COMMENTS;
    if (overflow > 0) {
      for (const stale of spreadsheetCellCommentsForKey(comments, key).slice(
        0,
        overflow,
      )) {
        comments.delete(cellCommentKey(stale));
      }
    }
  }, options.origin ?? SPREADSHEET_LOCAL_ORIGIN);
  return comment;
}

export function spreadsheetCommentsForSelection(
  document: Y.Doc,
  selection: SpreadsheetRealtimeRange | null,
  limit = MAX_CELL_COMMENTS,
): SpreadsheetCellComment[] {
  const normalized = normalizeRange(selection);
  if (!normalized) return [];
  const comments = document.getMap<unknown>(CELL_COMMENTS_MAP);
  const records: SpreadsheetCellComment[] = [];
  for (const key of cellKeysFromRanges([normalized])) {
    records.push(...spreadsheetCellCommentsForKey(comments, key));
  }
  return records
    .sort((left, right) => left.createdAt.localeCompare(right.createdAt))
    .slice(-limit);
}

export function observeSpreadsheetCellComments(
  document: Y.Doc,
  listener: () => void,
): () => void {
  const comments = document.getMap<unknown>(CELL_COMMENTS_MAP);
  comments.observe(listener);
  return () => comments.unobserve(listener);
}

function spreadsheetCellCommentsForKey(
  comments: Y.Map<unknown>,
  key: string,
): SpreadsheetCellComment[] {
  const parsedCellKey = parseCellKey(key);
  if (!parsedCellKey) return [];
  const [sheetId, row, column] = parsedCellKey;
  const records: SpreadsheetCellComment[] = [];
  for (const [commentKey, value] of comments.entries()) {
    const parsedCommentKey = parseCellCommentKey(commentKey);
    if (
      !parsedCommentKey ||
      parsedCommentKey[0] !== sheetId ||
      parsedCommentKey[1] !== row ||
      parsedCommentKey[2] !== column
    ) {
      continue;
    }
    const comment = normalizeSpreadsheetCellComment(value);
    if (comment) records.push(comment);
  }
  return dedupeSpreadsheetComments(records).sort((left, right) =>
    left.createdAt.localeCompare(right.createdAt),
  );
}

function dedupeSpreadsheetComments(
  comments: SpreadsheetCellComment[],
): SpreadsheetCellComment[] {
  const deduped = new Map<string, SpreadsheetCellComment>();
  for (const comment of comments) {
    deduped.set(comment.id, comment);
  }
  return Array.from(deduped.values());
}

function normalizeSpreadsheetCellComment(
  value: unknown,
): SpreadsheetCellComment | null {
  if (!isPlainObject(value)) return null;
  const sheetId = typeof value.sheetId === "string" ? value.sheetId : null;
  const row = numericOrNull(value.row);
  const column = numericOrNull(value.column);
  const id = typeof value.id === "string" ? value.id : null;
  const userId = typeof value.userId === "string" ? value.userId : null;
  const userName = typeof value.userName === "string" ? value.userName : null;
  const body =
    typeof value.body === "string"
      ? value.body.trim().slice(0, MAX_COMMENT_BODY_LENGTH)
      : null;
  const createdAt =
    typeof value.createdAt === "string" ? value.createdAt : null;
  if (
    !id ||
    !sheetId ||
    row === null ||
    column === null ||
    row < 0 ||
    column < 0 ||
    !userId ||
    !userName ||
    !body ||
    !createdAt
  ) {
    return null;
  }
  return {
    id,
    sheetId,
    row,
    column,
    userId,
    userName,
    body,
    mentions: normalizeCommentMentions(value.mentions),
    createdAt,
  };
}

function normalizeCommentMentions(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const mentions = new Set<string>();
  for (const mention of value) {
    if (typeof mention === "string" && /^[a-z0-9._-]{1,64}$/i.test(mention)) {
      mentions.add(mention.toLowerCase());
    }
    if (mentions.size >= 50) break;
  }
  return Array.from(mentions);
}

function mentionsFromCommentBody(body: string): string[] {
  const mentions = new Set<string>();
  const matcher = /(^|\s)@([A-Za-z0-9._-]{1,64})/g;
  let match: RegExpExecArray | null;
  while ((match = matcher.exec(body)) !== null) {
    mentions.add(match[2]!.toLowerCase());
  }
  return Array.from(mentions);
}
