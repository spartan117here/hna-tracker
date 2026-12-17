import { apiClient } from "../services/apiClient";
import type { PaginatedResponse } from "../types/api";

/**
 * Fetch all pages of a paginated endpoint up to maxPages so selectors
 * never silently truncate datasets larger than a single 200-row page.
 */
export async function fetchAllPaginated<T>(
  path: string,
  params: Record<string, string | number | boolean | undefined> = {},
  pageSize = 200,
  maxPages = 25
): Promise<{ items: T[]; total: number }> {
  const buildUrl = (page: number) => {
    const qs = new URLSearchParams();
    qs.set("page_size", String(pageSize));
    if (page > 1) qs.set("page", String(page));
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== "") {
        qs.set(k, String(v));
      }
    });
    return `${path}?${qs.toString()}`;
  };

  const first = (await apiClient.get<PaginatedResponse<T>>(buildUrl(1))).data;
  const items = Array.isArray(first?.items) ? [...first.items] : [];
  const total = first?.total ?? items.length;
  const totalPages = Math.min(
    maxPages,
    Math.max(1, first?.total_pages || Math.ceil(total / pageSize) || 1)
  );

  for (let page = 2; page <= totalPages; page += 1) {
    const next = (await apiClient.get<PaginatedResponse<T>>(buildUrl(page))).data;
    if (Array.isArray(next?.items)) {
      items.push(...next.items);
    }
  }

  return { items, total };
}

/**
 * Fetch a single paginated search slice (for server-searchable selectors with 1,000+ records).
 */
export async function fetchPagedSearch<T>(
  path: string,
  {
    search = "",
    page = 1,
    pageSize = 100,
    extraParams = {},
  }: {
    search?: string;
    page?: number;
    pageSize?: number;
    extraParams?: Record<string, string | number | boolean | undefined>;
  } = {}
): Promise<PaginatedResponse<T>> {
  const qs = new URLSearchParams();
  qs.set("page", String(page));
  qs.set("page_size", String(pageSize));
  if (search.trim()) qs.set("search", search.trim());
  Object.entries(extraParams).forEach(([k, v]) => {
    if (v !== undefined && v !== "") {
      qs.set(k, String(v));
    }
  });
  return (await apiClient.get<PaginatedResponse<T>>(`${path}?${qs.toString()}`)).data;
}
