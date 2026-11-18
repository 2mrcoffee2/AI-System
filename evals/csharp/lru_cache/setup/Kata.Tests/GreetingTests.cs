using Kata;
using Xunit;

namespace Kata.Tests;

public class GreetingTests
{
    [Fact]
    public void GreetsByName()
    {
        Assert.Equal("Привет, Мир!", Greeting.For("Мир"));
    }
}
