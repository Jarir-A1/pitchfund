import { Injectable, inject } from '@angular/core';
import { Api } from './api';
import type { components } from './api-types';

type Ticket = components['schemas']['DirectUploadTicket'];

/**
 * Sends one file (a proposal or slides) for a team's submission slot.
 *
 * When the server keeps files in Amazon S3 (decision D10), the file goes STRAIGHT to S3:
 *   1. POST {base}/direct-upload            the server checks type, size and access and
 *                                           returns a signed upload form
 *   2. POST the form and the file to S3      with real progress (XMLHttpRequest)
 *   3. POST {base}/direct-upload/complete    the server checks the contents and saves the version
 * So a large file never passes through the web server. When the server keeps files itself
 * (a laptop, a test setup), step 1 answers `direct: false` and the file is sent the usual
 * way (multipart).
 */
@Injectable({ providedIn: 'root' })
export class FileUploads {
  private readonly api = inject(Api);

  async send<T>(base: string, file: File, onProgress: (fraction: number) => void): Promise<T> {
    const ticket = await this.api.post<Ticket>(`${base}/direct-upload`, { filename: file.name, size: file.size });
    if (!ticket.direct || !ticket.url || !ticket.token) {
      const form = new FormData();
      form.append('file', file);
      return this.api.upload<T>(base, form);
    }
    await postToStorage(ticket.url, ticket.fields ?? {}, file, onProgress);
    onProgress(1);
    return this.api.post<T>(`${base}/direct-upload/complete`, { token: ticket.token });
  }
}

/** POST the signed form to S3. A plain XMLHttpRequest: it reports upload progress, and it
 *  sends no cookies or app headers to another site (S3 needs none of them). */
function postToStorage(url: string, fields: Record<string, string>, file: File, onProgress: (fraction: number) => void): Promise<void> {
  return new Promise<void>((resolve, reject) => {
    const form = new FormData();
    for (const [name, value] of Object.entries(fields)) form.append(name, value);
    form.append('file', file); // S3 reads the signed fields first: the file must be the last part
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total > 0) onProgress(Math.min(0.99, e.loaded / e.total));
    };
    xhr.onload = () => (xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(storageError(xhr.status, xhr.responseText))));
    xhr.onerror = () => reject(new Error('The file could not be sent. Check your internet connection and try again.'));
    xhr.ontimeout = xhr.onerror;
    xhr.send(form);
  });
}

/** S3 answers errors in XML, e.g. <Code>EntityTooLarge</Code>. */
function storageError(status: number, body: string): string {
  const code = /<Code>([^<]+)<\/Code>/.exec(body)?.[1];
  if (code === 'EntityTooLarge') return 'The file is larger than allowed.';
  if (code === 'AccessDenied' || code === 'ExpiredToken' || status === 403) {
    return 'The upload link has expired. Choose the file again.';
  }
  return `The file could not be stored (${code ?? `HTTP ${status}`}). Please try again.`;
}
