using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace Factory.QA
{
    /// <summary>A game object that reports part of the game's state to QA. Values must be JSON-friendly:
    /// null, bool, numbers, string, Vector2Int/Vector2/Vector3, IDictionary, IEnumerable.</summary>
    public interface IQAStateProvider
    {
        string Id { get; }
        IReadOnlyDictionary<string, object> Snapshot();
    }

    /// <summary>Accepts QA input. Route it through the same code path the player's input uses.
    /// Cheats arrive as "cheat:&lt;name&gt;" and only in the Editor or development builds.</summary>
    public interface IQAActionSink
    {
        bool Perform(string action, IReadOnlyDictionary<string, string> args);
    }

    public static class QARegistry
    {
        const int MaxErrors = 200;
        static readonly List<IQAStateProvider> providers = new();
        static readonly List<IQAActionSink> sinks = new();
        static readonly List<string> errors = new();
        static bool hooked;

        public static int Seed { get; private set; } = 12345;
        public static System.Random Rng { get; private set; } = new System.Random(12345);

        public static void Register(object o)
        {
            Hook();
            if (o is IQAStateProvider p && !providers.Contains(p)) providers.Add(p);
            if (o is IQAActionSink s && !sinks.Contains(s)) sinks.Add(s);
        }

        public static void Unregister(object o)
        {
            if (o is IQAStateProvider p) providers.Remove(p);
            if (o is IQAActionSink s) sinks.Remove(s);
        }

        public static void SetSeed(int seed)
        {
            Seed = seed;
            Rng = new System.Random(seed);
            UnityEngine.Random.InitState(seed);
        }

        public static bool CheatsAllowed => Application.isEditor || Debug.isDebugBuild;

        public static bool Perform(string action, IReadOnlyDictionary<string, string> args)
        {
            if (action.StartsWith("cheat:", StringComparison.Ordinal) && !CheatsAllowed) return false;
            var handled = false;
            foreach (var s in sinks.ToArray()) handled |= s.Perform(action, args ?? new Dictionary<string, string>());
            return handled;
        }

        public static Dictionary<string, object> State(ICollection<string> ids = null)
        {
            var ps = new Dictionary<string, object>();
            foreach (var p in providers)
                if (ids == null || ids.Count == 0 || ids.Contains(p.Id)) ps[p.Id] = p.Snapshot();
            return new Dictionary<string, object>
            {
                ["frame"] = Time.frameCount,
                ["time"] = Time.time,
                ["playing"] = Application.isPlaying,
                ["scene"] = UnityEngine.SceneManagement.SceneManager.GetActiveScene().name,
                ["seed"] = Seed,
                ["providers"] = ps,
                ["errorCount"] = errors.Count,
            };
        }

        public static List<string> Errors(int since = 0)
        {
            lock (errors) return errors.GetRange(Math.Min(since, errors.Count), errors.Count - Math.Min(since, errors.Count));
        }

        public static void ClearErrors() { lock (errors) errors.Clear(); }

        [RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.SubsystemRegistration)]
        static void ResetStatics()
        {
            providers.Clear();
            sinks.Clear();
            ClearErrors();
            Hook();
        }

        static void Hook()
        {
            if (hooked) return;
            hooked = true;
            Application.logMessageReceivedThreaded += (msg, stack, type) =>
            {
                if (type != LogType.Error && type != LogType.Exception && type != LogType.Assert) return;
                lock (errors)
                {
                    if (errors.Count >= MaxErrors) errors.RemoveAt(0);
                    errors.Add($"[{type}] f{Time.frameCount} {msg}\n{stack}");
                }
            };
        }

        /// <summary>"k=v;k=v" → dictionary. Kept dependency-free on purpose.</summary>
        public static Dictionary<string, string> ParseArgs(string s)
        {
            var d = new Dictionary<string, string>();
            if (string.IsNullOrWhiteSpace(s)) return d;
            foreach (var part in s.Split(';'))
            {
                var i = part.IndexOf('=');
                if (i > 0) d[part.Substring(0, i).Trim()] = part.Substring(i + 1).Trim();
            }
            return d;
        }
    }

    /// <summary>Minimal JSON writer for QA payloads.</summary>
    public static class QAJson
    {
        public static string Write(object o) { var sb = new StringBuilder(); W(sb, o); return sb.ToString(); }

        static void W(StringBuilder sb, object o)
        {
            switch (o)
            {
                case null: sb.Append("null"); break;
                case bool b: sb.Append(b ? "true" : "false"); break;
                case string s: Str(sb, s); break;
                case float f: sb.Append(float.IsFinite(f) ? f.ToString("R", CultureInfo.InvariantCulture) : "\"NaN\""); break;
                case double d: sb.Append(double.IsFinite(d) ? d.ToString("R", CultureInfo.InvariantCulture) : "\"NaN\""); break;
                case int or long or short or byte or uint or ulong: sb.Append(Convert.ToString(o, CultureInfo.InvariantCulture)); break;
                case Enum e: Str(sb, e.ToString()); break;
                case Vector2Int v: sb.Append($"[{v.x},{v.y}]"); break;
                case Vector2 v: sb.Append('['); W(sb, v.x); sb.Append(','); W(sb, v.y); sb.Append(']'); break;
                case Vector3 v: sb.Append('['); W(sb, v.x); sb.Append(','); W(sb, v.y); sb.Append(','); W(sb, v.z); sb.Append(']'); break;
                case IDictionary dict:
                    sb.Append('{'); var first = true;
                    foreach (DictionaryEntry kv in dict) { if (!first) sb.Append(','); first = false; Str(sb, kv.Key.ToString()); sb.Append(':'); W(sb, kv.Value); }
                    sb.Append('}'); break;
                case IEnumerable<KeyValuePair<string, object>> rod:
                    sb.Append('{'); var f2 = true;
                    foreach (var kv in rod) { if (!f2) sb.Append(','); f2 = false; Str(sb, kv.Key); sb.Append(':'); W(sb, kv.Value); }
                    sb.Append('}'); break;
                case IEnumerable seq:
                    sb.Append('['); var f3 = true;
                    foreach (var x in seq) { if (!f3) sb.Append(','); f3 = false; W(sb, x); }
                    sb.Append(']'); break;
                default: Str(sb, o.ToString()); break;
            }
        }

        static void Str(StringBuilder sb, string s)
        {
            sb.Append('"');
            foreach (var c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default: if (c < 0x20) sb.Append($"\\u{(int)c:x4}"); else sb.Append(c); break;
                }
            }
            sb.Append('"');
        }
    }
}
