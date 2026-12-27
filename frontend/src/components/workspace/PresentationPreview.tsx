import { useEffect, useRef, useState } from "react";
import type { PptxViewer } from "@aiden0z/pptx-renderer";
import { ChevronLeft, ChevronRight } from "lucide-react";

export function PresentationPreview({ data }: { data: Blob }) {
  const host = useRef<HTMLDivElement>(null);
  const viewer = useRef<PptxViewer | null>(null);
  const [index, setIndex] = useState(0);
  const [count, setCount] = useState(0);
  const [busy, setBusy] = useState(true);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    const container = host.current!;
    async function open() {
      const [{ PptxViewer, RECOMMENDED_ZIP_LIMITS }, bytes] = await Promise.all([
        import("@aiden0z/pptx-renderer"), data.arrayBuffer(),
      ]);
      if (signal.aborted) return;
      const deck = new PptxViewer(container, {
        fitMode: "contain",
        externalMedia: "block",
        zipLimits: RECOMMENDED_ZIP_LIMITS,
        lazyMedia: true,
      });
      viewer.current = deck;
      await deck.open(bytes, { renderMode: "slide", signal });
      if (signal.aborted) return;
      if (!deck.slideCount) throw new Error("No slides");
      setCount(deck.slideCount);
      setBusy(false);
    }
    setIndex(0);
    setBusy(true);
    setFailed(false);
    open().catch(() => { if (!signal.aborted) setFailed(true); });
    return () => {
      controller.abort();
      viewer.current?.destroy();
      viewer.current = null;
      container.replaceChildren();
    };
  }, [data]);

  async function move(next: number) {
    const deck = viewer.current;
    if (!deck || busy || next < 0 || next >= count) return;
    setBusy(true);
    try {
      await deck.goToSlide(next);
      if (deck === viewer.current) setIndex(next);
    } catch {
      if (deck === viewer.current) setFailed(true);
    } finally {
      if (deck === viewer.current) setBusy(false);
    }
  }

  return (
    <div className="w-full min-w-0 text-sm text-slate-700">
      <div className="relative h-[min(49vw,57vh)] overflow-hidden rounded-lg bg-slate-200">
        <div ref={host} inert className="h-full w-full overflow-hidden" />
        {(failed || busy) && (
          <div role="status" className="absolute inset-0 grid place-items-center bg-slate-100 p-4 text-center">
            {failed ? "Could not display this presentation. Download it to open in PowerPoint." : "Preparing slide…"}
          </div>
        )}
      </div>
      {!failed && count > 0 && (
        <div className="mt-3 flex items-center justify-center gap-4">
          <button type="button" aria-label="Previous slide" disabled={busy || index === 0}
            className="rounded-lg border bg-white p-2 disabled:opacity-40" onClick={() => void move(index - 1)}>
            <ChevronLeft size={18} />
          </button>
          <span aria-live="polite" className="tabular-nums">Slide {index + 1} of {count}</span>
          <button type="button" aria-label="Next slide" disabled={busy || index + 1 === count}
            className="rounded-lg border bg-white p-2 disabled:opacity-40" onClick={() => void move(index + 1)}>
            <ChevronRight size={18} />
          </button>
        </div>
      )}
    </div>
  );
}
