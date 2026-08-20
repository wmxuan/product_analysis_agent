// 设置全局状态：模式 + Key 配置状态 + 加载/保存/验证。
// App 顶栏徽标 & 首跑提示条与 SettingsPanel 共享此 store；保存后立即生效。

import { create } from "zustand";
import { api, ApiError, NetworkError } from "../api/restClient";
import type { SettingsInfo, SettingsUpdateReq, VerifyResult } from "../types";

interface SettingsStoreState {
  info: SettingsInfo | null;
  loading: boolean;
  saving: boolean;
  verifying: boolean;
  error: string | null;
  verifyResult: VerifyResult | null;
  load: () => Promise<void>;
  save: (body: SettingsUpdateReq) => Promise<boolean>;
  verify: () => Promise<boolean>;
}

export const useSettingsStore = create<SettingsStoreState>((set) => ({
  info: null,
  loading: false,
  saving: false,
  verifying: false,
  error: null,
  verifyResult: null,

  load: async () => {
    set({ loading: true, error: null });
    try {
      const info = await api.getSettings();
      set({ info, loading: false });
    } catch (e) {
      set({ loading: false, error: errMsg(e) });
    }
  },

  save: async (body) => {
    set({ saving: true, error: null, verifyResult: null });
    try {
      const info = await api.updateSettings(body);
      set({ info, saving: false });
      return true;
    } catch (e) {
      set({ saving: false, error: errMsg(e) });
      return false;
    }
  },

  verify: async () => {
    set({ verifying: true, error: null });
    try {
      const r = await api.verifyKey();
      set({ verifyResult: r, verifying: false });
      return true;
    } catch (e) {
      set({ verifying: false, error: errMsg(e) });
      return false;
    }
  },
}));

function errMsg(err: unknown): string {
  if (err instanceof NetworkError) return err.message;
  if (err instanceof ApiError) return err.detail || err.message;
  if (err instanceof Error) return err.message;
  return "未知错误";
}
