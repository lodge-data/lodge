import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useAuth } from "@/providers/AuthProvider";
import type { GeoPointerInfo, LngLat, DrawnPolygon } from "../drawing/types";
import {
  ANNOTATION_HANDLE_LAYER_ID,
  ANNOTATION_LABEL_LAYER_ID,
  ANNOTATION_PATH_LAYER_ID,
  ANNOTATION_POINT_LAYER_ID,
  createGeoAnnotationLayers,
  type AnnotationVertexRef,
} from "./layers";
import type { GeoDrawingHandlers } from "../drawing/useGeoDrawing";
import type { GeoAnnotation, GeoAnnotationMode, GeoAnnotationTone } from "./types";

const MAX_ANNOTATIONS = 100;

interface Params {
  annotations: GeoAnnotation[];
  onChange: (annotations: GeoAnnotation[]) => void;
  onSelect: (annotation: GeoAnnotation) => void;
}

function coordinate(info: GeoPointerInfo): LngLat | null {
  const raw = info.coordinate;
  if (!raw || raw.length < 2) return null;
  const [longitude, latitude] = raw;
  if (!Number.isFinite(longitude) || !Number.isFinite(latitude)) return null;
  if (longitude < -180 || longitude > 180 || latitude < -90 || latitude > 90) return null;
  return [longitude, latitude];
}

function annotationVertex(info: GeoPointerInfo): AnnotationVertexRef | null {
  if (info.layer?.id !== ANNOTATION_HANDLE_LAYER_ID) return null;
  const object = info.object as Partial<AnnotationVertexRef> | undefined;
  if (!object || typeof object.annotationId !== "string") return null;
  if (typeof object.index !== "number" || !object.position) return null;
  return {
    annotationId: object.annotationId,
    index: object.index,
    position: object.position,
  };
}

export function annotationFromPick(info: GeoPointerInfo): GeoAnnotation | null {
  if (
    info.layer?.id !== ANNOTATION_PATH_LAYER_ID &&
    info.layer?.id !== ANNOTATION_POINT_LAYER_ID &&
    info.layer?.id !== ANNOTATION_LABEL_LAYER_ID
  ) return null;
  const object = info.object as Partial<GeoAnnotation> | undefined;
  return object?.id && object.geometry ? (object as GeoAnnotation) : null;
}

export function moveAnnotationVertex(
  annotation: GeoAnnotation,
  index: number,
  position: LngLat,
): GeoAnnotation {
  if (annotation.geometry.type === "Point") {
    if (index !== 0) return annotation;
    return { ...annotation, geometry: { type: "Point", coordinates: position } };
  }
  const coordinates = annotation.geometry.type === "LineString"
    ? annotation.geometry.coordinates
    : annotation.geometry.coordinates[0] ?? [];
  if (index < 0 || index >= coordinates.length) return annotation;
  const next = coordinates.map((coordinate, vertexIndex) =>
    vertexIndex === index ? position : coordinate,
  );
  return {
    ...annotation,
    geometry: annotation.geometry.type === "LineString"
      ? { type: "LineString", coordinates: next }
      : { type: "Polygon", coordinates: [next] },
  };
}

export function useGeoAnnotations({ annotations, onChange, onSelect }: Params) {
  const { user } = useAuth();
  const actor = useMemo(
    () => user
      ? { id: user.user_id, name: user.display_name || user.email }
      : null,
    [user],
  );
  const [mode, setMode] = useState<GeoAnnotationMode>("pan");
  const [label, setLabel] = useState("");
  const [description, setDescription] = useState("");
  const [tone, setTone] = useState<GeoAnnotationTone>("amber");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draft, setDraft] = useState<LngLat[]>([]);
  const [drag, setDrag] = useState<{
    ref: AnnotationVertexRef;
    position: LngLat;
  } | null>(null);
  const annotationsRef = useRef(annotations);
  const dragRef = useRef(drag);
  useEffect(() => {
    annotationsRef.current = annotations;
    dragRef.current = drag;
  }, [annotations, drag]);
  const add = useCallback(
    (annotation: GeoAnnotation) => {
      onChange([...annotations, annotation].slice(-MAX_ANNOTATIONS));
    },
    [annotations, onChange],
  );
  const create = useCallback(
    (kind: GeoAnnotation["kind"], geometry: GeoAnnotation["geometry"], fallback: string) => {
      const annotation: GeoAnnotation = {
        id: crypto.randomUUID(),
        kind,
        label: label.trim() || fallback,
        description: description.trim() || undefined,
        tone,
        geometry,
        created_at: new Date().toISOString(),
        author_id: actor?.id,
        author_name: actor?.name,
        revisions: [],
        comments: [],
      };
      add(annotation);
      setSelectedId(annotation.id);
      onSelect(annotation);
      setLabel("");
      setDescription("");
    },
    [actor, add, description, label, onSelect, tone],
  );
  const onClick = useCallback(
    (info: GeoPointerInfo) => {
      const existing = annotationFromPick(info);
      if (existing) {
        setDraft([]);
        setMode("pan");
        setSelectedId(existing.id);
        onSelect(existing);
        return true;
      }
      if (mode === "pan") return false;
      const point = coordinate(info);
      if (!point) return false;
      if (mode === "line") {
        setDraft((current) => [...current, point]);
      } else {
        create(mode, { type: "Point", coordinates: point }, mode === "text" ? "Note" : "Point");
        setMode("pan");
      }
      return true;
    },
    [create, mode, onSelect],
  );
  const finishLine = useCallback(() => {
    if (draft.length < 2) return;
    create("line", { type: "LineString", coordinates: draft }, "Route");
    setDraft([]);
    setMode("pan");
  }, [create, draft]);
  const addPolygon = useCallback(
    (zone: DrawnPolygon) =>
      create("polygon", zone.geometry, zone.name || "Area"),
    [create],
  );
  const remove = useCallback(
    (id: string) => {
      onChange(annotations.filter((annotation) => annotation.id !== id));
      setSelectedId((current) => (current === id ? null : current));
    },
    [annotations, onChange],
  );
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.isContentEditable ||
          target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT")
      ) return;
      if (event.key === "Escape" && (selectedId || mode !== "pan" || draft.length > 0)) {
        setSelectedId(null);
        setDraft([]);
        setMode("pan");
        event.preventDefault();
      }
      if (event.key === "Delete" && selectedId) {
        remove(selectedId);
        event.preventDefault();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [draft.length, mode, remove, selectedId]);
  const select = useCallback(
    (annotation: GeoAnnotation) => {
      setSelectedId(annotation.id);
      onSelect(annotation);
    },
    [onSelect],
  );
  const update = useCallback(
    (id: string, patch: Pick<GeoAnnotation, "label" | "description" | "tone">) =>
      onChange(
        annotations.map((annotation) => {
          if (annotation.id !== id) return annotation;
          const label = patch.label.slice(0, 512);
          const description = patch.description?.slice(0, 2_000) || undefined;
          if (
            annotation.label === label &&
            annotation.description === description &&
            (annotation.tone ?? "amber") === patch.tone
          ) return annotation;
          const timestamp = new Date().toISOString();
          return {
            ...annotation,
            ...patch,
            label,
            description,
            updated_at: timestamp,
            revisions: [
              ...(annotation.revisions ?? []),
              {
                updated_at: timestamp,
                author_id: actor?.id,
                author_name: actor?.name,
                label: annotation.label,
                description: annotation.description,
                tone: annotation.tone,
              },
            ].slice(-50),
          };
        }),
      ),
    [actor, annotations, onChange],
  );
  const addComment = useCallback(
    (id: string, body: string) => {
      const text = body.trim().slice(0, 2_000);
      if (!text) return;
      onChange(
        annotations.map((annotation) =>
          annotation.id === id
            ? {
                ...annotation,
                comments: [
                  ...(annotation.comments ?? []),
                  {
                    id: crypto.randomUUID(),
                    body: text,
                    author_id: actor?.id,
                    author_name: actor?.name,
                    created_at: new Date().toISOString(),
                  },
                ].slice(-100),
              }
            : annotation,
        ),
      );
    },
    [actor, annotations, onChange],
  );
  const onDragStart = useCallback((info: GeoPointerInfo): boolean => {
    const ref = annotationVertex(info);
    const position = coordinate(info);
    if (!ref || !position) return false;
    const next = { ref, position };
    dragRef.current = next;
    setDrag(next);
    return true;
  }, []);
  const onDrag = useCallback((info: GeoPointerInfo): boolean => {
    const current = dragRef.current;
    if (!current) return false;
    const position = coordinate(info);
    if (position) {
      const next = { ref: current.ref, position };
      dragRef.current = next;
      setDrag(next);
    }
    return true;
  }, []);
  const onDragEnd = useCallback((info: GeoPointerInfo): boolean => {
    const current = dragRef.current;
    if (!current) return false;
    const position = coordinate(info) ?? current.position;
    const next = annotationsRef.current.map((annotation) =>
      annotation.id === current.ref.annotationId
        ? {
            ...moveAnnotationVertex(annotation, current.ref.index, position),
            updated_at: new Date().toISOString(),
          }
        : annotation,
    );
    dragRef.current = null;
    setDrag(null);
    onChange(next);
    return true;
  }, [onChange]);
  const renderAnnotations = useMemo(() => {
    if (!drag) return annotations;
    return annotations.map((annotation) =>
      annotation.id === drag.ref.annotationId
        ? moveAnnotationVertex(annotation, drag.ref.index, drag.position)
        : annotation,
    );
  }, [annotations, drag]);
  const layers = useMemo(
    () => createGeoAnnotationLayers(renderAnnotations, draft, select, selectedId),
    [draft, renderAnnotations, select, selectedId],
  );
  const dragHandlers: GeoDrawingHandlers = useMemo(() => ({
    onClick: () => false,
    onHover: () => undefined,
    onDragStart,
    onDrag,
    onDragEnd,
  }), [onDrag, onDragEnd, onDragStart]);
  return {
    mode,
    setMode: (next: GeoAnnotationMode) => {
      setMode(next);
      if (next !== "line") setDraft([]);
    },
    label,
    setLabel,
    description,
    setDescription,
    tone,
    setTone,
    selectedId,
    clearSelection: () => setSelectedId(null),
    select,
    update,
    addComment,
    draft,
    finishLine,
    cancel: () => {
      setDraft([]);
      setMode("pan");
    },
    addPolygon,
    remove,
    layers,
    onClick,
    dragHandlers,
    dragging: drag !== null,
  };
}
