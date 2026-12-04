import { useQueryClient } from '@tanstack/react-query';
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

import {
  api,
  ApiError,
  getCompanyId,
  onSessionExpired,
  refreshAccessToken,
  setAccessToken,
  setCompanyId,
} from '@/lib/api';
import type { Me } from '@/lib/types';

type Status = 'loading' | 'anonymous' | 'authenticated';

type AuthContextValue = {
  status: Status;
  me: Me | null;
  login: (email: string, password: string, otp?: string) => Promise<void>;
  /** Start a session from an access token another endpoint issued (sign-up verification). */
  acceptSession: (access: string) => Promise<void>;
  logout: () => Promise<void>;
  switchCompany: (publicId: string) => Promise<void>;
  reload: () => Promise<void>;
  /** `can('employee.create')` or `can('employee.view', 'company')` for a minimum scope */
  can: (code: string, scope?: string) => boolean;
};

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>('loading');
  const [me, setMe] = useState<Me | null>(null);
  const queryClient = useQueryClient();

  const loadMe = useCallback(async () => {
    const data = await api<Me>('/auth/me/');
    if (data.company && data.company.public_id !== getCompanyId())
      setCompanyId(data.company.public_id);
    setMe(data);
    setStatus('authenticated');
  }, []);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const ok = await refreshAccessToken();
      if (cancelled) return;
      if (!ok) {
        setStatus('anonymous');
        return;
      }
      try {
        await loadMe();
      } catch {
        if (!cancelled) setStatus('anonymous');
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [loadMe]);

  useEffect(
    () =>
      onSessionExpired(() => {
        setAccessToken(null);
        setMe(null);
        setStatus('anonymous');
        queryClient.clear();
      }),
    [queryClient],
  );

  const acceptSession = useCallback(
    async (access: string) => {
      setAccessToken(access);
      queryClient.clear();
      try {
        await loadMe();
      } catch (e) {
        // the remembered company belongs to someone who used this browser before
        if (e instanceof ApiError && e.status === 403 && getCompanyId()) {
          setCompanyId(null);
          await loadMe();
        } else throw e;
      }
    },
    [loadMe, queryClient],
  );

  const login = useCallback(
    async (email: string, password: string, otp?: string) => {
      const { access } = await api<{ access: string }>('/auth/login/', {
        method: 'POST',
        body: { email, password, ...(otp ? { otp } : {}) },
      });
      await acceptSession(access);
    },
    [acceptSession],
  );

  const logout = useCallback(async () => {
    try {
      await fetch('/api/v1/auth/logout/', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-Refresh': '1' },
      });
    } finally {
      setAccessToken(null);
      setMe(null);
      setStatus('anonymous');
      queryClient.clear();
    }
  }, [queryClient]);

  const switchCompany = useCallback(
    async (publicId: string) => {
      setCompanyId(publicId);
      queryClient.clear();
      try {
        await loadMe();
      } catch (e) {
        if (e instanceof ApiError && e.status === 403) {
          setCompanyId(null);
          await loadMe();
        } else throw e;
      }
    },
    [loadMe, queryClient],
  );

  const value = useMemo<AuthContextValue>(() => {
    const rank: Record<string, number> = { own: 1, team: 2, department: 3, branch: 4, company: 5 };
    return {
      status,
      me,
      login,
      acceptSession,
      logout,
      switchCompany,
      reload: loadMe,
      can: (code, scope) => {
        const scopes = me?.permissions[code];
        if (!scopes?.length) return false;
        if (!scope) return true;
        return scopes.some((s) => (rank[s] ?? 0) >= (rank[scope] ?? 0));
      },
    };
  }, [status, me, login, acceptSession, logout, switchCompany, loadMe]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
