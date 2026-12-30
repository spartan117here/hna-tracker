import axios from "axios";

export function resolveApiBaseUrl(
  envBaseUrl: string | undefined = import.meta.env.VITE_API_BASE_URL,
  isDev: boolean = import.meta.env.DEV
): string {
  const raw = (envBaseUrl || "").trim().replace(/\/+$/, "");
  if (isDev && (!raw || /^https?:\/\/(localhost|127\.0\.0\.1):8000\/api\/v1$/i.test(raw))) {
    return "/api/v1";
  }
  return raw || "http://localhost:8000/api/v1";
}

const API_BASE_URL = resolveApiBaseUrl();

export const apiClient = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    "Content-Type": "application/json",
  },
});

apiClient.interceptors.request.use((config) => {
  const token = localStorage.getItem("hna_access_token");
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401 && !window.location.pathname.includes("/login")) {
      localStorage.removeItem("hna_access_token");
      localStorage.removeItem("hna_user");
      window.location.href = "/login";
    }
    return Promise.reject(error);
  }
);

export function extractErrorMessage(err: unknown): string {
  if (axios.isAxiosError(err)) {
    const detail = err.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => d.msg || JSON.stringify(d)).join("; ");
    return err.message || "Request failed";
  }
  return err instanceof Error ? err.message : "Unexpected error";
}

export function extractLoginError(err: unknown): { title: string; message: string } {
  if (axios.isAxiosError(err)) {
    if (!err.response) {
      return {
        title: "Connection Error",
        message:
          "Unable to reach the HNA Tracker backend server. Check your internet connection, API URL (VITE_API_BASE_URL), or CORS settings.",
      };
    }
    const status = err.response.status;
    if (status === 401) {
      return { title: "Invalid Credentials", message: extractErrorMessage(err) };
    }
    if (status === 422) {
      return { title: "Invalid Input", message: extractErrorMessage(err) };
    }
    if (status === 429) {
      return { title: "Too Many Attempts", message: extractErrorMessage(err) };
    }
    if (status === 404) {
      return {
        title: "API Endpoint Not Found",
        message: "Login endpoint was not found. Verify VITE_API_BASE_URL includes '/api/v1'.",
      };
    }
    if (status >= 500) {
      return {
        title: "Server Error",
        message: "The server encountered a backend or database error during sign-in. Please try again shortly.",
      };
    }
  }
  return { title: "Sign-In Error", message: extractErrorMessage(err) };
}
