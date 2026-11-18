using System;
using System.IO;
using UnityEngine;

namespace Game
{
    /// <summary>Данные сохранения (JsonUtility сериализует публичные поля).</summary>
    [Serializable]
    public class SaveData
    {
        public int level;
        public float health;
        public string[] items = Array.Empty<string>();
    }

    /// <summary>Сохранение в persistentDataPath.</summary>
    public static class SaveSystem
    {
        public static void Save(SaveData data, string fileName)
        {
            if (data == null) throw new ArgumentNullException(nameof(data));
            File.WriteAllText(PathFor(fileName), JsonUtility.ToJson(data, true));
        }

        public static bool TryLoad(string fileName, out SaveData data)
        {
            data = null;
            string path = PathFor(fileName);
            if (!File.Exists(path)) return false;
            try
            {
                data = JsonUtility.FromJson<SaveData>(File.ReadAllText(path));
            }
            catch (ArgumentException)
            {
                return false;
            }
            return data != null;
        }

        private static string PathFor(string fileName)
        {
            if (string.IsNullOrWhiteSpace(fileName) || fileName.Contains("/") || fileName.Contains("\\")
                || fileName.Contains(".."))
            {
                throw new ArgumentException("Нужно имя файла без пути", nameof(fileName));
            }
            return Path.Combine(Application.persistentDataPath, fileName);
        }
    }
}
