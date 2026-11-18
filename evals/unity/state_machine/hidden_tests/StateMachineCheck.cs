namespace AgentOSChecks
{
    internal sealed class IdleState : Game.IState
    {
        public void Enter() { }
        public void Tick(float deltaTime) { }
        public void Exit() { }
    }

    internal static class StateMachineCheck
    {
        internal static Game.IState Use()
        {
            var machine = new Game.StateMachine();
            machine.ChangeState(new IdleState());
            machine.Tick(0.016f);
            return machine.Current;
        }
    }
}
