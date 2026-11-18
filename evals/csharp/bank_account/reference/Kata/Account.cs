namespace Kata;

/// <summary>Банковский счёт без овердрафта.</summary>
public sealed class Account
{
    /// <summary>Остаток.</summary>
    public decimal Balance { get; private set; }

    /// <summary>Пополнить.</summary>
    public void Deposit(decimal amount)
    {
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(amount);
        Balance += amount;
    }

    /// <summary>Снять.</summary>
    public void Withdraw(decimal amount)
    {
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(amount);
        if (amount > Balance)
        {
            throw new InvalidOperationException("Недостаточно средств");
        }

        Balance -= amount;
    }
}
