// src/ui/toastContext.js
import { createContext, useContext } from "react";

export const ToastContext = createContext({ show: () => {} });

// show(text, tone) puts a short message in the corner (Toast.jsx).
export function useToast() {
  return useContext(ToastContext);
}
