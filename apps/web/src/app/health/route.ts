// Cloud Run's startup probe. Says nothing about the API behind this service.
export const dynamic = 'force-dynamic';

export function GET(): Response {
  return Response.json({ status: 'ok', role: 'web' });
}
