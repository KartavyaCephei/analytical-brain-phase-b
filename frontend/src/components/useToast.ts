import { useCallback, useRef, useState } from "react";

export type ToastState = { id: number; message: string } | null;

/** Show a short confirmation ("Saved", "Undone") with <Toast>; a new one replaces the old. */
export function useToast() {
  const [toast, setToast] = useState<ToastState>(null);
  const next = useRef(0);
  const show = useCallback((message: string) => {
    next.current += 1;
    setToast({ id: next.current, message });
  }, []);
  const hide = useCallback(() => {
    setToast(null);
  }, []);
  return { toast, show, hide };
}
