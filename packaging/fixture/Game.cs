// The smoke test's assembly: a component with two fields, and the few engine classes it stands on.
namespace UnityEngine
{
    public class Object { }
    public class Component : Object { }
    public class Behaviour : Component { }
    public class MonoBehaviour : Behaviour { }
}

namespace Game
{
    public class Gun : UnityEngine.MonoBehaviour
    {
        public int rounds;
        public string label;
    }
}
