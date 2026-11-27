import { Component, inject } from '@angular/core';
import { TranslatePipe, TranslateService } from '@ngx-translate/core';
import { ExportService } from './export.service';

@Component({
  selector: 'app-task-list',
  imports: [TranslatePipe],
  templateUrl: './task-list.component.html',
})
export class TaskListComponent {
  private translate = inject(TranslateService);
  private exporter = inject(ExportService);
  tasks: string[] = [];

  clear() {
    if (confirm('Delete every finished task?')) {
      this.tasks = [];
    }
  }

  export() {
    this.exporter.download(this.tasks);
  }
}
