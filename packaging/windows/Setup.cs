// SPDX-FileCopyrightText: 2026 Digital Archon
// SPDX-License-Identifier: GPL-3.0-or-later
// Built with the .NET Framework compiler supplied by Windows 11.
using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Windows.Forms;

sealed class Setup : Form {
    const string NameOfApp = "DAHungarianTutor";
    readonly BackgroundWorker worker = new BackgroundWorker {
        WorkerReportsProgress = true, WorkerSupportsCancellation = true
    };
    readonly Label message = new Label { AutoSize = true, MaximumSize = new Size(460, 0) };
    readonly ProgressBar progress = new ProgressBar { Width = 460, Height = 18 };
    readonly Button action = new Button { AutoSize = true, Text = "Install" };
    readonly Button cancel = new Button { AutoSize = true, Text = "Cancel" };
    readonly string target;
    readonly Timer stopLimit = new Timer { Interval = 2500 };
    bool installed;

    Setup(string installFolder, string menuFolder) {
        Text = "Install " + NameOfApp;
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font = SystemFonts.MessageBoxFont;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        var panel = new FlowLayoutPanel { AutoSize = true, FlowDirection = FlowDirection.TopDown,
            WrapContents = false, Padding = new Padding(18) };
        var buttons = new FlowLayoutPanel { AutoSize = true };
        buttons.Controls.AddRange(new Control[] { action, cancel });
        panel.Controls.AddRange(new Control[] { message, progress, buttons });
        Controls.Add(panel);
        using (var zip = Payload())
        using (var input = new StreamReader(zip.GetEntry("version.txt").Open())) {
            string version = input.ReadToEnd().Trim();
            target = Path.Combine(installFolder, NameOfApp, version);
            message.Text = "Install " + NameOfApp + " " + version + " for your account and add it to Start?\n\n"
                           + target + "\n\nYour lessons and progress are kept separately.";
        }
        worker.DoWork += (s, e) => {
            try { Extract(target, worker); }
            catch (OperationCanceledException) { e.Cancel = true; return; }
            // The user's Start menu may be on a redirected drive.
            try { CreateShortcut(menuFolder); }
            catch (Exception error) { e.Result = error.Message; }
        };
        worker.ProgressChanged += (s, e) => progress.Value = e.ProgressPercentage;
        worker.RunWorkerCompleted += Complete;
        action.Click += (s, e) => {
            if (installed) {
                Process.Start(Path.Combine(target, "pythonw.exe"), "-I -m dateacher");
                Close();
            } else {
                action.Enabled = false;
                message.Text = "Installing the tutor and its recordings…";
                worker.RunWorkerAsync();
            }
        };
        cancel.Click += (s, e) => Close();
        stopLimit.Tick += (s, e) => Close();
        FormClosing += (s, e) => {
            if (worker.IsBusy && !stopLimit.Enabled) {
                e.Cancel = true;
                worker.CancelAsync();
                stopLimit.Start();
                message.Text = "Stopping…";
            }
        };
    }

    static ZipArchive Payload() {
        return new ZipArchive(Assembly.GetExecutingAssembly().GetManifestResourceStream("Payload"));
    }

    static void Extract(string dest, BackgroundWorker job) {
        if (Directory.Exists(dest))
            throw new IOException("That folder already exists. Move it aside before reinstalling.\n" + dest);
        string temp = Path.Combine(Path.GetDirectoryName(dest), Path.GetRandomFileName());
        Directory.CreateDirectory(temp);
        try {
            using (var zip = Payload()) {
                int count = 0, last = -1;
                foreach (var item in zip.Entries) {
                    if (job != null && job.CancellationPending) throw new OperationCanceledException();
                    string path = Path.GetFullPath(Path.Combine(temp, item.FullName));
                    if (!path.StartsWith(temp + "\\", StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("Invalid package path.");
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    using (var input = item.Open())
                    using (var output = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                        input.CopyTo(output);
                    int percent = 100 * ++count / zip.Entries.Count;
                    if (job != null && percent != last) job.ReportProgress(percent);
                    last = percent;
                }
            }
            if (job != null && job.CancellationPending) throw new OperationCanceledException();
            Directory.Move(temp, dest);
        } finally {
            if (Directory.Exists(temp)) Directory.Delete(temp, true);
        }
    }

    void CreateShortcut(string folder) {
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(Path.Combine(folder, NameOfApp + ".lnk"));
        link.TargetPath = Path.Combine(target, "pythonw.exe");
        link.Arguments = "-I -m dateacher";
        link.WorkingDirectory = target;
        link.IconLocation = Path.Combine(target, "dateacher.ico");
        link.Save();
    }

    void Complete(object sender, RunWorkerCompletedEventArgs e) {
        if (e.Cancelled || stopLimit.Enabled) { Close(); return; }
        cancel.Text = "Close";
        if (e.Error != null) {
            message.Text = "Installation failed. " + e.Error.Message;
            return;
        }
        installed = true;
        action.Text = "Open DAHungarianTutor";
        action.Enabled = true;
        if (e.Result == null) {
            message.Text = "Ready. Look for the tutor beside the clock or under the arrow there. "
                + "Adding the first lessons and recordings can take several minutes.";
        } else {
            message.Text = "Installed in " + target + ". Could not add the Start shortcut. "
                           + e.Result;
        }
    }

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        try {
            if (args.Length == 2 && args[0] == "--extract")
                Extract(Path.GetFullPath(args[1]), null);
            else Application.Run(new Setup(
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                             "Programs"),
                Environment.GetFolderPath(Environment.SpecialFolder.Programs)));
            return 0;
        } catch (Exception error) {
            if (args.Length == 0) MessageBox.Show(error.Message, NameOfApp);
            else Console.Error.WriteLine(error);
            return 1;
        }
    }
}
