namespace Kata;

/// <summary>Кэш с вытеснением давно не использованных элементов.</summary>
public sealed class LruCache<TKey, TValue>
    where TKey : notnull
{
    private readonly int capacity;
    private readonly Dictionary<TKey, LinkedListNode<(TKey Key, TValue Value)>> index = new();
    private readonly LinkedList<(TKey Key, TValue Value)> order = new();

    /// <summary>Создать кэш на capacity элементов.</summary>
    public LruCache(int capacity)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(capacity, 1);
        this.capacity = capacity;
    }

    /// <summary>Число элементов.</summary>
    public int Count => index.Count;

    /// <summary>Добавить или обновить значение.</summary>
    public void Put(TKey key, TValue value)
    {
        if (index.TryGetValue(key, out var node))
        {
            order.Remove(node);
        }
        else if (index.Count == capacity)
        {
            var oldest = order.Last!;
            order.RemoveLast();
            index.Remove(oldest.Value.Key);
        }

        index[key] = order.AddFirst((key, value));
    }

    /// <summary>Получить значение и отметить его свежим.</summary>
    public bool TryGet(TKey key, out TValue value)
    {
        if (!index.TryGetValue(key, out var node))
        {
            value = default!;
            return false;
        }

        order.Remove(node);
        order.AddFirst(node);
        value = node.Value.Value;
        return true;
    }
}
