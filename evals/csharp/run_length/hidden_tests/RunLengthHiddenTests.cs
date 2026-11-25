using Kata;
using Xunit;

namespace Hidden.Tests;

public class RunLengthTests
{
    [Theory]
    [InlineData("", "")]
    [InlineData("aaabcc", "3a1b2c")]
    [InlineData("zzzzzzzzzzzz", "12z")]
    public void EncodesAndDecodes(string text, string encoded)
    {
        Assert.Equal(encoded, RunLength.Encode(text));
        Assert.Equal(text, RunLength.Decode(encoded));
    }

    [Fact]
    public void RejectsInvalid()
    {
        Assert.Throws<FormatException>(() => RunLength.Decode("a3"));
        Assert.Throws<FormatException>(() => RunLength.Decode("3"));
        Assert.Throws<ArgumentNullException>(() => RunLength.Encode(null!));
    }
}
