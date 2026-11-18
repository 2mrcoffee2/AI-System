using Kata;
using Xunit;

namespace Hidden.Tests;

public class LruCacheTests
{
    [Fact]
    public void EvictsLeastRecentlyUsed()
    {
        var cache = new LruCache<string, int>(2);
        cache.Put("a", 1);
        cache.Put("b", 2);
        Assert.True(cache.TryGet("a", out var a));
        Assert.Equal(1, a);
        cache.Put("c", 3);
        Assert.False(cache.TryGet("b", out _));
        Assert.True(cache.TryGet("a", out _));
        Assert.True(cache.TryGet("c", out var c));
        Assert.Equal(3, c);
        Assert.Equal(2, cache.Count);
    }

    [Fact]
    public void UpdatesExistingKey()
    {
        var cache = new LruCache<int, string>(2);
        cache.Put(1, "x");
        cache.Put(2, "y");
        cache.Put(1, "z");
        cache.Put(3, "w");
        Assert.True(cache.TryGet(1, out var value));
        Assert.Equal("z", value);
        Assert.False(cache.TryGet(2, out _));
        Assert.Throws<ArgumentOutOfRangeException>(() => new LruCache<int, int>(0));
    }
}
