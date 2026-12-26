export async function request<T>(url: string, method = 'POST', body?: unknown, keepalive = false): Promise<T> {
  const res = await fetch(url, {
    method,
    keepalive,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    throw new Error(typeof data?.detail === 'string' ? data.detail : `Something went wrong (${res.status})`);
  }
  return data as T;
}

export const message = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong');
