import { Injectable } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class ExportService {
  download(rows: string[]) {
    if (rows.length === 0) {
      alert('There is nothing to export yet.');
      return;
    }
    const blob = new Blob([rows.join('\n')], { type: 'text/plain' });
    window.open(URL.createObjectURL(blob));
  }
}
