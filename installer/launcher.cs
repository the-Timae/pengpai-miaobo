using System;
using System.Diagnostics;
using System.IO;
class Launcher {
  static void Main() {
    string d = AppDomain.CurrentDomain.BaseDirectory;
    string exe = Path.Combine(d, "runtime", "bin", "javaw.exe");
    string jar = Path.Combine(d, "app", "MiPlay4.jar");
    if (!File.Exists(exe) || !File.Exists(jar)) { File.WriteAllText(Path.Combine(d, "launcher.err"), "missing runtime or jar"); return; }
    string args = "-Dfile.encoding=UTF-8 -Dmiplay.home=\"" + d.TrimEnd('\\') + "\" -cp \"" + jar + "\" MiPlay4";
    var psi = new ProcessStartInfo(exe, args);
    psi.WorkingDirectory = d;
    psi.UseShellExecute = false;
    Process.Start(psi);
  }
}