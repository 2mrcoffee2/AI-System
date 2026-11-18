using Kata;
using Xunit;

namespace Hidden.Tests;

public class BoundedLifoTests
{
    [Fact]
    public void PushesAndPopsInLifoOrder()
    {
        var stack = new BoundedLifo<string>(2);
        stack.Push("a");
        stack.Push("b");
        Assert.Equal(2, stack.Count);
        Assert.True(stack.TryPeek(out var top));
        Assert.Equal("b", top);
        Assert.Equal("b", stack.Pop());
        Assert.Equal("a", stack.Pop());
        Assert.False(stack.TryPeek(out _));
    }

    [Fact]
    public void EnforcesBounds()
    {
        var stack = new BoundedLifo<int>(1);
        stack.Push(1);
        Assert.Throws<InvalidOperationException>(() => stack.Push(2));
        stack.Pop();
        Assert.Throws<InvalidOperationException>(() => stack.Pop());
        Assert.Throws<ArgumentOutOfRangeException>(() => new BoundedLifo<int>(0));
        Assert.Equal(1, stack.Capacity);
    }
}
