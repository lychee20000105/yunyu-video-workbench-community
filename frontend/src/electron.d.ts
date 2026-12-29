export {};

declare global {
  interface Window {
    YunyuClient?: {
      isDesktop?: boolean;
      accountBrowserStatus: (accountIds: string[], operatingAccountId?: string) => Promise<{ supported: boolean; profiles: any[] }>;
      openAccountBrowser: (payload: Record<string, unknown>) => Promise<{ ok: boolean; supported: boolean; profile?: any; message?: string }>;
      testAccountBrowserProxy: (payload: Record<string, unknown>) => Promise<{ ok: boolean; egressIp?: string; profile?: any; message?: string }>;
      clearAccountBrowserData: (payload: Record<string, unknown>) => Promise<{ ok: boolean; profile?: any; message?: string }>;
      auditAccountEnvironment: (payload: Record<string, unknown>) => Promise<{ ok: boolean; report?: any; profile?: any; message?: string }>;
    };
  }
}
