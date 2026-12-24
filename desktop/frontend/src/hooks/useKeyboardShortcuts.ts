import { useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { NAV_ITEMS } from "../navigation";

/** ⌘1–⌘9 jump to the first nine sidebar sections; ⌘, opens Settings. */
export function useKeyboardShortcuts() {
  const navigate = useNavigate();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
      if (e.key === ",") {
        e.preventDefault();
        navigate("/settings");
        return;
      }
      const n = Number(e.key);
      if (n >= 1 && n <= 9 && NAV_ITEMS[n - 1]) {
        e.preventDefault();
        navigate(NAV_ITEMS[n - 1].path);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [navigate]);
}
