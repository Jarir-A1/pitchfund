/**
 * Query key of "who is signed in". Kept in its own file so both the HTTP interceptor (core/api.ts)
 * and AuthService (core/auth.ts) can use it without importing each other.
 */
export const ME_KEY = ['me'] as const;
