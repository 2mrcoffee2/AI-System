namespace Kata;

/// <summary>Стек ограниченной ёмкости.</summary>
public sealed class BoundedLifo<T>
{
    private readonly List<T> items;

    /// <summary>Создать с ёмкостью capacity.</summary>
    public BoundedLifo(int capacity)
    {
        ArgumentOutOfRangeException.ThrowIfLessThan(capacity, 1);
        Capacity = capacity;
        items = new List<T>(capacity);
    }

    /// <summary>Ёмкость.</summary>
    public int Capacity { get; }

    /// <summary>Число элементов.</summary>
    public int Count => items.Count;

    /// <summary>Положить элемент.</summary>
    public void Push(T item)
    {
        if (items.Count == Capacity)
        {
            throw new InvalidOperationException("Стек заполнен");
        }

        items.Add(item);
    }

    /// <summary>Снять верхний элемент.</summary>
    public T Pop()
    {
        if (items.Count == 0)
        {
            throw new InvalidOperationException("Стек пуст");
        }

        var item = items[^1];
        items.RemoveAt(items.Count - 1);
        return item;
    }

    /// <summary>Посмотреть верхний элемент.</summary>
    public bool TryPeek(out T item)
    {
        if (items.Count == 0)
        {
            item = default!;
            return false;
        }

        item = items[^1];
        return true;
    }
}
