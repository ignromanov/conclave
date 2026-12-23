import type { Problem } from './types';

/** A refusal the interface can word: the code comes from the server, 'offline' and 'restarted' from here. */
export class ApiError extends Error {
  constructor(readonly problem: Problem) { super(problem.detail); }
}

const token = () => document.querySelector<HTMLMetaElement>('meta[name="conclave-csrf"]')?.content ?? '';

export async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  let answer: Response;
  try {
    answer = await fetch(path, {
      method,
      headers: method === 'GET' ? {} : { 'Content-Type': 'application/json', 'X-Conclave-CSRF': token() },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    throw new ApiError({ code: 'offline', detail: String(e) });
  }
  const data = await answer.json().catch(() => null);
  if (answer.ok && data) return data as T;
  const problem: Problem = data?.error ?? { code: 'failed', detail: 'HTTP ' + answer.status };
  // The token lives as long as the server process, so an open page outlives it after a restart.
  throw new ApiError(problem.code === 'forbidden' ? { ...problem, code: 'restarted' } : problem);
}

export const asProblem = (e: unknown): Problem => (e instanceof ApiError ? e.problem : { code: 'failed', detail: String(e) });
