import os
import sys
import shutil
import threading
import time
from queue import Queue, Empty
from collections import deque
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# ======================
# Multi-queue directory scanner (producer) + file copier (consumer)
# ======================

class FileMoverUI(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Multi-Queue Dir Scan + File Copy (Live Queue View)")
        self.geometry("1300x860")

        # --------- State / Config ---------
        self.source_dir = tk.StringVar(value=r"")
        self.destination_dir = tk.StringVar(value=r"")
        self.dir_queue_count = tk.IntVar(value=4)
        self.file_queue_count = tk.IntVar(value=4)
        self.move_mode = tk.BooleanVar(value=False)
        self.preserve_metadata = tk.BooleanVar(value=True)
        self.follow_symlinks = tk.BooleanVar(value=False)
        self.status_text = tk.StringVar(value="Ready")

        # Counters
        self.total_files = 0
        self.queued_files = 0
        self.processed_files = 0
        self.error_files = 0

        # Queues / Shadows / Threads
        self.dir_queues = []
        self.file_queues = []
        self.dir_shadow_pending = []
        self.file_shadow_pending = []
        self.dir_threads = []
        self.file_threads = []

        self.stop_event = threading.Event()
        self.running = False
        self.monitor_thread = None

        # UI
        self._build_ui()
        self.after(300, self._refresh_ui_periodic)

    # ---------------- UI Building ----------------
    def _build_ui(self):
        top = ttk.Frame(self, padding=10)
        top.pack(side=tk.TOP, fill=tk.X)

        # Source
        ttk.Label(top, text="Source:").grid(row=0, column=0, sticky="w")
        src_entry = ttk.Entry(top, textvariable=self.source_dir, width=100)
        src_entry.grid(row=0, column=1, sticky="we", padx=5)
        ttk.Button(top, text="Browse", command=self._browse_source).grid(row=0, column=2, padx=5)

        # Destination
        ttk.Label(top, text="Destination:").grid(row=1, column=0, sticky="w")
        dst_entry = ttk.Entry(top, textvariable=self.destination_dir, width=100)
        dst_entry.grid(row=1, column=1, sticky="we", padx=5)
        ttk.Button(top, text="Browse", command=self._browse_dest).grid(row=1, column=2, padx=5)

        # Options row
        opts = ttk.Frame(top)
        opts.grid(row=2, column=0, columnspan=3, sticky="we", pady=(8, 0))

        # Queue counts
        ttk.Label(opts, text="Dir queues:").pack(side=tk.LEFT)
        dir_spin = ttk.Spinbox(opts, from_=1, to=64, textvariable=self.dir_queue_count, width=5)
        dir_spin.pack(side=tk.LEFT, padx=(5, 15))

        ttk.Label(opts, text="File queues:").pack(side=tk.LEFT)
        file_spin = ttk.Spinbox(opts, from_=1, to=64, textvariable=self.file_queue_count, width=5)
        file_spin.pack(side=tk.LEFT, padx=(5, 15))

        ttk.Checkbutton(opts, text="Move (delete source after copy)", variable=self.move_mode).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(opts, text="Preserve metadata (copy2)", variable=self.preserve_metadata).pack(side=tk.LEFT, padx=10)
        ttk.Checkbutton(opts, text="Follow symlinks", variable=self.follow_symlinks).pack(side=tk.LEFT, padx=10)

        # Buttons
        btns = ttk.Frame(top)
        btns.grid(row=3, column=0, columnspan=3, sticky="we", pady=(10, 0))
        self.start_btn = ttk.Button(btns, text="Start", command=self.start)
        self.start_btn.pack(side=tk.LEFT)
        self.stop_btn = ttk.Button(btns, text="Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side=tk.LEFT, padx=5)
        ttk.Button(btns, text="Open Destination", command=self._open_destination).pack(side=tk.LEFT, padx=5)
        ttk.Button(btns, text="Exit", command=self._on_exit).pack(side=tk.RIGHT)

        # Progress/Status
        prog_frame = ttk.Frame(self, padding=(10, 0))
        prog_frame.pack(side=tk.TOP, fill=tk.X)
        self.prog = ttk.Progressbar(prog_frame, mode="determinate")
        self.prog.pack(side=tk.TOP, fill=tk.X, pady=(10, 5))
        self.status_label = ttk.Label(prog_frame, textvariable=self.status_text)
        self.status_label.pack(side=tk.TOP, anchor="w")

        # Split area: Left(Dir queues) | Right(File queues)
        split = ttk.PanedWindow(self, orient=tk.HORIZONTAL)
        split.pack(side=tk.TOP, fill=tk.BOTH, expand=True, padx=10, pady=10)

        # Dir queues notebook
        dir_panel = ttk.LabelFrame(split, text="Directory Queues (scan)", padding=5)
        self.dir_nb = ttk.Notebook(dir_panel)
        self.dir_nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        split.add(dir_panel, weight=1)

        # File queues notebook
        file_panel = ttk.LabelFrame(split, text="File Queues (copy/move)", padding=5)
        self.file_nb = ttk.Notebook(file_panel)
        self.file_nb.pack(side=tk.TOP, fill=tk.BOTH, expand=True)
        split.add(file_panel, weight=1)

        # Log
        log_frame = ttk.LabelFrame(self, text="Log", padding=5)
        log_frame.pack(side=tk.BOTTOM, fill=tk.BOTH, expand=False, padx=10, pady=(0, 10))
        self.log = tk.Text(log_frame, height=10, wrap="none")
        self.log.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        yscroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        yscroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.log.configure(yscrollcommand=yscroll.set)

        # Grid config
        top.columnconfigure(1, weight=1)

    # ------------- Helpers -------------
    def _browse_source(self):
        path = filedialog.askdirectory(title="Select Source Folder")
        if path:
            self.source_dir.set(path)

    def _browse_dest(self):
        path = filedialog.askdirectory(title="Select Destination Folder")
        if path:
            self.destination_dir.set(path)

    def _open_destination(self):
        d = self.destination_dir.get().strip()
        if not d or not os.path.isdir(d):
            messagebox.showwarning("Open Destination", "Destination folder not found.")
            return
        if os.name == "nt":
            os.startfile(d)
        elif os.name == "posix":
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            try:
                os.system(f'{opener} "{d}"')
            except Exception:
                pass

    def _on_exit(self):
        if self.running:
            if not messagebox.askyesno("Exit", "A job is running. Stop and exit?"):
                return
            self.stop()
        self.destroy()

    def _log(self, msg):
        ts = time.strftime("%H:%M:%S")
        self.log.insert(tk.END, f"[{ts}] {msg}\n")
        self.log.see(tk.END)

    # ------------- Start / Stop -------------
    def start(self):
        if self.running:
            return

        src = self.source_dir.get().strip()
        dst = self.destination_dir.get().strip()
        if not src or not os.path.isdir(src):
            messagebox.showerror("Error", "Valid source directory required.")
            return
        if not dst:
            messagebox.showerror("Error", "Valid destination directory required.")
            return
        os.makedirs(dst, exist_ok=True)

        dq = max(1, min(64, int(self.dir_queue_count.get())))
        fq = max(1, min(64, int(self.file_queue_count.get())))
        self.dir_queue_count.set(dq)
        self.file_queue_count.set(fq)

        # Reset state
        self._clear_notebooks()
        self.stop_event.clear()
        self.running = True
        self.total_files = 0
        self.queued_files = 0
        self.processed_files = 0
        self.error_files = 0
        self.prog["value"] = 0
        self.prog["maximum"] = 1  # dynamic

        # Build queues / shadow / tabs
        self.dir_queues = [Queue() for _ in range(dq)]
        self.file_queues = [Queue() for _ in range(fq)]
        self.dir_shadow_pending = [deque() for _ in range(dq)]
        self.file_shadow_pending = [deque() for _ in range(fq)]
        self.dir_threads = []
        self.file_threads = []

        # Create tabs for Dir queues
        self.dir_queue_tabs = []
        for i in range(dq):
            frame = ttk.Frame(self.dir_nb)
            self.dir_nb.add(frame, text=f"DirQ {i} (0)")
            lbl = ttk.Label(frame, text=f"Pending: 0")
            lbl.pack(side=tk.TOP, anchor="w", padx=5, pady=(5, 0))
            lb = tk.Listbox(frame, height=18, selectmode=tk.BROWSE)
            lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
            sc = ttk.Scrollbar(frame, orient="vertical", command=lb.yview)
            sc.pack(side=tk.RIGHT, fill=tk.Y)
            lb.configure(yscrollcommand=sc.set)
            frame._count_label = lbl
            frame._listbox = lb
            self.dir_queue_tabs.append(frame)

        # Create tabs for File queues
        self.file_queue_tabs = []
        for i in range(fq):
            frame = ttk.Frame(self.file_nb)
            self.file_nb.add(frame, text=f"FileQ {i} (0)")
            lbl = ttk.Label(frame, text=f"Pending: 0")
            lbl.pack(side=tk.TOP, anchor="w", padx=5, pady=(5, 0))
            lb = tk.Listbox(frame, height=18, selectmode=tk.BROWSE)
            lb.pack(side=tk.LEFT, fill=tk.BOTH, expand=True, padx=5, pady=5)
            sc = ttk.Scrollbar(frame, orient="vertical", command=lb.yview)
            sc.pack(side=tk.RIGHT, fill=tk.Y)
            lb.configure(yscrollcommand=sc.set)
            frame._count_label = lbl
            frame._listbox = lb
            self.file_queue_tabs.append(frame)

        # Launch directory workers (producers)
        for i in range(dq):
            t = threading.Thread(target=self._dir_worker, args=(i,), daemon=True)
            t.start()
            self.dir_threads.append(t)

        # Launch file workers (consumers)
        for i in range(fq):
            t = threading.Thread(target=self._file_worker, args=(i,), daemon=True)
            t.start()
            self.file_threads.append(t)

        # Seed: put root directory to dir queues
        self._enqueue_dir(src)

        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.status_text.set("Scanning (dirs) & Enqueuing (files)...")
        self._log(f"Started dir-workers={dq}, file-workers={fq}")

        # Monitor thread: wait until all done then cleanup
        self.monitor_thread = threading.Thread(target=self._wait_and_cleanup_normal, daemon=True)
        self.monitor_thread.start()

    def stop(self):
        if not self.running:
            return
        self._log("Stopping requested...")
        self.stop_event.set()

        self._send_sentinels_and_join(force=True)

        self.running = False
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.status_text.set("Stopped by user.")
        self._log("Stopped.")

    # ------------- Enqueue helpers -------------
    def _assign_dir_qidx(self) -> int:
        sizes = [len(d) for d in self.dir_shadow_pending]
        if not sizes:
            return 0
        return min(range(len(sizes)), key=lambda i: sizes[i])

    def _assign_file_qidx(self) -> int:
        sizes = [len(d) for d in self.file_shadow_pending]
        if not sizes:
            return 0
        return min(range(len(sizes)), key=lambda i: sizes[i])

    def _enqueue_dir(self, dir_path: str):
        # Skip symlink if not following
        if os.path.islink(dir_path) and not self.follow_symlinks.get():
            return
        idx = self._assign_dir_qidx()
        self.dir_shadow_pending[idx].append(dir_path)
        self.dir_queues[idx].put(dir_path)

    def _enqueue_file(self, file_path: str):
        # Skip symlink if not following
        if os.path.islink(file_path) and not self.follow_symlinks.get():
            return
        rel = os.path.relpath(file_path, start=self.source_dir.get().strip())
        idx = self._assign_file_qidx()
        self.file_shadow_pending[idx].append((file_path, rel))
        self.file_queues[idx].put((file_path, rel))
        self.queued_files += 1
        self.total_files += 1

    # ------------- Workers -------------
    def _dir_worker(self, worker_id: int):
        q = self.dir_queues[worker_id]
        while True:
            try:
                item = q.get(timeout=0.5)
            except Empty:
                if self.stop_event.is_set():
                    continue
                else:
                    continue
            if item is None:
                q.task_done()
                break

            try:
                self.dir_shadow_pending[worker_id].remove(item)
            except Exception:
                pass

            current = item
            try:
                try:
                    entries = os.listdir(current)
                except PermissionError:
                    self._log(f"[DirT{worker_id}] Permission denied: {current}")
                    self.error_files += 1
                    q.task_done()
                    continue
                except FileNotFoundError:
                    self._log(f"[DirT{worker_id}] Disappeared: {current}")
                    q.task_done()
                    continue
                except Exception as e:
                    self._log(f"[DirT{worker_id}] listdir error '{current}': {e}")
                    self.error_files += 1
                    q.task_done()
                    continue

                for name in entries:
                    if self.stop_event.is_set():
                        break
                    path = os.path.join(current, name)
                    try:
                        if os.path.islink(path) and not self.follow_symlinks.get():
                            continue
                        if os.path.isdir(path):
                            self._enqueue_dir(path)
                        else:
                            self._enqueue_file(path)
                    except PermissionError:
                        self._log(f"[DirT{worker_id}] Permission denied: {path}")
                        self.error_files += 1
                    except FileNotFoundError:
                        self._log(f"[DirT{worker_id}] Missing during scan: {path}")
                        self.error_files += 1
                    except Exception as e:
                        self._log(f"[DirT{worker_id}] Scan error '{path}': {e}")
                        self.error_files += 1

            finally:
                q.task_done()

    def _file_worker(self, worker_id: int):
        q = self.file_queues[worker_id]
        while True:
            try:
                item = q.get(timeout=0.5)
            except Empty:
                if self.stop_event.is_set():
                    continue
                else:
                    continue
            if item is None:
                q.task_done()
                break

            src_path, rel_path = item

            try:
                dq = self.file_shadow_pending[worker_id]
                for t in list(dq):
                    if t[0] == src_path and t[1] == rel_path:
                        dq.remove(t)
                        break
            except Exception:
                pass

            try:
                dest_root = self.destination_dir.get().strip()
                dest_path = os.path.join(dest_root, rel_path)
                os.makedirs(os.path.dirname(dest_path), exist_ok=True)

                if self.move_mode.get():
                    if self.preserve_metadata.get():
                        shutil.copy2(src_path, dest_path)
                    else:
                        shutil.copy(src_path, dest_path)
                    try:
                        os.unlink(src_path)
                    except Exception:
                        shutil.move(src_path, dest_path)
                else:
                    if self.preserve_metadata.get():
                        shutil.copy2(src_path, dest_path)
                    else:
                        shutil.copy(src_path, dest_path)

            except Exception as e:
                self._log(f"[FileT{worker_id}] ERROR '{src_path}': {e}")
                self.error_files += 1
            finally:
                self.processed_files += 1
                q.task_done()

    # ------------- Monitor / Cleanup -------------
    def _wait_and_cleanup_normal(self):
        try:
            for dq in self.dir_queues:
                dq.join()
            for fq in self.file_queues:
                fq.join()
            self._send_sentinels_and_join(force=False)

            self.running = False
            self.start_btn.config(state="normal")
            self.stop_btn.config(state="disabled")
            self.status_text.set("Completed." if self.error_files == 0 else f"Completed with errors: {self.error_files}")
            self._log("All workers finished.")

        except Exception as e:
            self._log(f"[Monitor] ERROR: {e}")
            self._send_sentinels_and_join(force=True)
            self.running = False
            self.start_btn.config(state="normal")
            self.stop_btn.config(state="disabled")
            self.status_text.set("Completed with errors (monitor).")

    def _send_sentinels_and_join(self, force: bool):
        for i, q in enumerate(self.dir_queues):
            q.put(None)
        for i, q in enumerate(self.file_queues):
            q.put(None)

        for t in self.dir_threads:
            try:
                t.join()
            except RuntimeError:
                pass
        for t in self.file_threads:
            try:
                t.join()
            except RuntimeError:
                pass

    # ------------- UI Refresh -------------
    def _refresh_ui_periodic(self):
        max_total = max(1, self.total_files)
        self.prog["maximum"] = max_total
        self.prog["value"] = min(self.processed_files, max_total)

        if self.running:
            self.status_text.set(
                f"DirsQ:{len(self.dir_queues)} FilesQ:{len(self.file_queues)} | "
                f"Queued(files): {self.queued_files:,} / Total discovered: {self.total_files:,} | "
                f"Processed: {self.processed_files:,} | Errors: {self.error_files:,}"
            )

        # Dir queues notebook update
        for i, frame in enumerate(getattr(self, "dir_queue_tabs", [])):
            snapshot = list(self.dir_shadow_pending[i])  # list of dir paths
            self.dir_nb.tab(frame, text=f"DirQ {i} ({len(snapshot)})")
            frame._count_label.config(text=f"Pending: {len(snapshot)}")
            lb = frame._listbox
            lb.delete(0, tk.END)
            src_root = self.source_dir.get().strip()
            for p in snapshot[:500]:
                try:
                    rel = os.path.relpath(p, start=src_root)
                except Exception:
                    rel = p
                lb.insert(tk.END, rel)
            if len(snapshot) > 500:
                lb.insert(tk.END, f"... and {len(snapshot) - 500} more")

        # File queues notebook update
        for i, frame in enumerate(getattr(self, "file_queue_tabs", [])):
            snapshot = list(self.file_shadow_pending[i])  # list of (src, rel)
            self.file_nb.tab(frame, text=f"FileQ {i} ({len(snapshot)})")
            frame._count_label.config(text=f"Pending: {len(snapshot)}")
            lb = frame._listbox
            lb.delete(0, tk.END)
            for tup in snapshot[:500]:
                lb.insert(tk.END, tup[1])  # rel path
            if len(snapshot) > 500:
                lb.insert(tk.END, f"... and {len(snapshot) - 500} more")

        self.after(300, self._refresh_ui_periodic)

    def _clear_notebooks(self):
        for tab_id in getattr(self, "dir_nb", ttk.Notebook()).tabs():
            self.dir_nb.forget(tab_id)
        for tab_id in getattr(self, "file_nb", ttk.Notebook()).tabs():
            self.file_nb.forget(tab_id)

# ======================
# Run
# ======================

if __name__ == "__main__":
    app = FileMoverUI()
    app.mainloop()