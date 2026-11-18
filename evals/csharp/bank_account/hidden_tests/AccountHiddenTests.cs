using Kata;
using Xunit;

namespace Hidden.Tests;

public class AccountTests
{
    [Fact]
    public void DepositsAndWithdraws()
    {
        var account = new Account();
        account.Deposit(100.50m);
        account.Withdraw(0.50m);
        Assert.Equal(100m, account.Balance);
    }

    [Fact]
    public void RejectsInvalidOperationsWithoutChangingBalance()
    {
        var account = new Account();
        account.Deposit(10m);
        Assert.Throws<InvalidOperationException>(() => account.Withdraw(11m));
        Assert.Throws<ArgumentOutOfRangeException>(() => account.Deposit(0m));
        Assert.Throws<ArgumentOutOfRangeException>(() => account.Withdraw(-1m));
        Assert.Equal(10m, account.Balance);
    }
}
