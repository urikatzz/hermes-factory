using System.Linq;
using Unity.Pipeline.Commands;
using UnityEditor;
using UnityEngine.SceneManagement;

namespace Factory.QA.Editor
{
    /// <summary>unity command qa &lt;name&gt; — every result is a JSON string.</summary>
    public static class QACommands
    {
        [CliCommand("qa", "state", "Game state from every IQAStateProvider, as JSON")]
        public static string State([CliArg("ids", "Comma-separated provider ids (default: all)")] string ids = "")
        {
            var filter = string.IsNullOrWhiteSpace(ids) ? null : ids.Split(',').Select(s => s.Trim()).ToList();
            return QAJson.Write(QARegistry.State(filter));
        }

        [CliCommand("qa", "input", "Send an action to the game's IQAActionSinks (Play mode)")]
        public static string Input(
            [CliArg("action", "Action name, e.g. turn, restart")] string action,
            [CliArg("args", "Arguments as k=v;k=v, e.g. dir=up")] string args = "")
        {
            if (!EditorApplication.isPlaying) return Err("not in Play mode");
            var ok = QARegistry.Perform(action, QARegistry.ParseArgs(args));
            return QAJson.Write(new System.Collections.Generic.Dictionary<string, object> { ["accepted"] = ok, ["frame"] = UnityEngine.Time.frameCount });
        }

        [CliCommand("qa", "cheat", "Run a cheat on the game (Editor/dev builds only)")]
        public static string Cheat(
            [CliArg("name", "Cheat name, e.g. place_food, set_dir, pause")] string name,
            [CliArg("args", "Arguments as k=v;k=v")] string args = "")
        {
            if (!EditorApplication.isPlaying) return Err("not in Play mode");
            var ok = QARegistry.Perform("cheat:" + name, QARegistry.ParseArgs(args));
            return QAJson.Write(new System.Collections.Generic.Dictionary<string, object> { ["ok"] = ok, ["frame"] = UnityEngine.Time.frameCount });
        }

        [CliCommand("qa", "seed", "Seed QARegistry.Rng and UnityEngine.Random; optionally set the time scale")]
        public static string Seed([CliArg("seed", "Seed")] int seed = 12345, [CliArg("timescale", "Time.timeScale")] float timescale = 1f)
        {
            QARegistry.SetSeed(seed);
            UnityEngine.Time.timeScale = timescale;
            return QAJson.Write(new System.Collections.Generic.Dictionary<string, object> { ["seed"] = seed, ["timescale"] = timescale });
        }

        [CliCommand("qa", "errors", "Errors and exceptions logged since an index")]
        public static string Errors([CliArg("since", "Index of the first error to return")] int since = 0)
        {
            var e = QARegistry.Errors(since);
            return QAJson.Write(new System.Collections.Generic.Dictionary<string, object> { ["since"] = since, ["count"] = e.Count, ["errors"] = e });
        }

        [CliCommand("qa", "reset", "Reload the active scene with the current seed (Play mode)")]
        public static string Reset()
        {
            if (!EditorApplication.isPlaying) return Err("not in Play mode");
            QARegistry.SetSeed(QARegistry.Seed);
            QARegistry.ClearErrors();
            SceneManager.LoadScene(SceneManager.GetActiveScene().buildIndex >= 0 ? SceneManager.GetActiveScene().name : SceneManager.GetActiveScene().path);
            return QAJson.Write(new System.Collections.Generic.Dictionary<string, object> { ["ok"] = true, ["seed"] = QARegistry.Seed });
        }

        static string Err(string m) => QAJson.Write(new System.Collections.Generic.Dictionary<string, object> { ["error"] = m });
    }
}
