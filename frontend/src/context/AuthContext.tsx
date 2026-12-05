import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { apiClient } from "../services/apiClient";
import type { RoleCode, TokenResponse, User } from "../types/api";

interface AuthContextValue {
  user: User | null;
  token: string | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => Promise<void>;
  hasRole: (...codes: RoleCode[]) => boolean;
  hasPermission: (perm: string) => boolean;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [token, setToken] = useState<string | null>(() => localStorage.getItem("hna_access_token"));
  const [user, setUser] = useState<User | null>(() => {
    const raw = localStorage.getItem("hna_user");
    return raw ? (JSON.parse(raw) as User) : null;
  });
  const [loading, setLoading] = useState<boolean>(Boolean(token));

  useEffect(() => {
    if (!token) {
      setLoading(false);
      return;
    }
    apiClient
      .get<User>("/auth/me")
      .then((res) => {
        setUser(res.data);
        localStorage.setItem("hna_user", JSON.stringify(res.data));
      })
      .catch(() => {
        localStorage.removeItem("hna_access_token");
        localStorage.removeItem("hna_user");
        setToken(null);
        setUser(null);
      })
      .finally(() => setLoading(false));
  }, [token]);

  const login = useCallback(async (username: string, password: string) => {
    const res = await apiClient.post<TokenResponse>("/auth/login", {
      username,
      password,
    });
    localStorage.setItem("hna_access_token", res.data.access_token);
    localStorage.setItem("hna_user", JSON.stringify(res.data.user));
    setToken(res.data.access_token);
    setUser(res.data.user);
  }, []);

  const logout = useCallback(async () => {
    try {
      if (localStorage.getItem("hna_access_token")) {
        await apiClient.post("/auth/logout");
      }
    } catch {
      // Ignore network/expired-token errors during logout cleanup
    } finally {
      localStorage.removeItem("hna_access_token");
      localStorage.removeItem("hna_user");
      setToken(null);
      setUser(null);
    }
  }, []);

  const hasRole = useCallback(
    (..._codes: RoleCode[]) => Boolean(user),
    [user]
  );

  const hasPermission = useCallback(
    (perm: string) => {
      if (!user) return false;
      return user.permissions.length === 0 || user.permissions.includes(perm);
    },
    [user]
  );

  return (
    <AuthContext.Provider value={{ user, token, loading, login, logout, hasRole, hasPermission }}>
      {children}
    </AuthContext.Provider>
  );
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}
