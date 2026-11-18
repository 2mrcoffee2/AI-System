using Kata;
using Xunit;

namespace Hidden.Tests;

public class FizzBuzzTests
{
    [Theory]
    [InlineData(1, "1")]
    [InlineData(3, "Fizz")]
    [InlineData(10, "Buzz")]
    [InlineData(45, "FizzBuzz")]
    public void Says(int n, string expected)
    {
        Assert.Equal(expected, FizzBuzz.Say(n));
    }

    [Fact]
    public void BuildsSequence()
    {
        Assert.Equal(new[] { "1", "2", "Fizz", "4", "Buzz" }, FizzBuzz.Sequence(5));
        Assert.Empty(FizzBuzz.Sequence(0));
    }

    [Fact]
    public void RejectsInvalid()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => FizzBuzz.Say(0));
        Assert.Throws<ArgumentOutOfRangeException>(() => FizzBuzz.Sequence(-1));
    }
}
