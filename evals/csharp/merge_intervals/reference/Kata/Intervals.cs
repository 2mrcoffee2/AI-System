namespace Kata;

/// <summary>Объединение отрезков.</summary>
public static class Intervals
{
    /// <summary>Объединить пересекающиеся и соприкасающиеся отрезки.</summary>
    public static IReadOnlyList<(int Start, int End)> Merge(IEnumerable<(int Start, int End)> items)
    {
        ArgumentNullException.ThrowIfNull(items);
        var sorted = items.ToList();
        if (sorted.Exists(item => item.Start > item.End))
        {
            throw new ArgumentException("Начало отрезка больше конца", nameof(items));
        }

        sorted.Sort((left, right) => left.Start.CompareTo(right.Start));
        var result = new List<(int Start, int End)>();
        foreach (var item in sorted)
        {
            if (result.Count > 0 && item.Start <= result[^1].End)
            {
                result[^1] = (result[^1].Start, Math.Max(result[^1].End, item.End));
            }
            else
            {
                result.Add(item);
            }
        }

        return result;
    }
}
