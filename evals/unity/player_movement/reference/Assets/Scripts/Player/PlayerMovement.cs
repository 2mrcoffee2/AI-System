using UnityEngine;

namespace Game
{
    /// <summary>Движение игрока по плоскости XZ через Rigidbody.</summary>
    [RequireComponent(typeof(Rigidbody))]
    public sealed class PlayerMovement : MonoBehaviour
    {
        [SerializeField, Min(0f)] private float speed = 5f;
        private Rigidbody body;
        private Vector2 input;

        public float Speed => speed;

        public void SetInput(Vector2 value)
        {
            input = Vector2.ClampMagnitude(value, 1f);
        }

        private void Awake()
        {
            body = GetComponent<Rigidbody>();
        }

        private void Update()
        {
            SetInput(new Vector2(Input.GetAxisRaw("Horizontal"), Input.GetAxisRaw("Vertical")));
        }

        private void FixedUpdate()
        {
            var step = new Vector3(input.x, 0f, input.y) * (speed * Time.fixedDeltaTime);
            body.MovePosition(body.position + step);
        }
    }
}
