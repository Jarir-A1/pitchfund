import { Injectable, inject } from '@angular/core';
import { ToastService } from './toast';

/** Copy text and show a short confirmation. */
@Injectable({ providedIn: 'root' })
export class ClipboardService {
  private readonly toast = inject(ToastService);

  async copy(text: string, label = 'Link'): Promise<boolean> {
    try {
      await navigator.clipboard.writeText(text);
      this.toast.success(`${label} copied.`);
      return true;
    } catch {
      this.toast.error('Could not copy. Select the text and copy it by hand.');
      return false;
    }
  }
}
