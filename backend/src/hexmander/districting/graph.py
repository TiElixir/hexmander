"""The hex adjacency graph used for districting. Pure functions.

Node ids are the hex `idx`, so an assignment array indexes straight into every per-hex array. Edges come from the
stored `neighbours`, bridge edges included. Population is the node attribute `population`.
"""

from collections.abc import Sequence

import networkx as nx
import numpy as np
from numpy.typing import NDArray

POPULATION = "population"


def build_graph(neighbours: Sequence[Sequence[int]], population: Sequence[float] | NDArray[np.floating]) -> nx.Graph:
    if len(neighbours) != len(population):
        raise ValueError(f"{len(neighbours)} neighbour lists but {len(population)} populations")
    graph = nx.Graph()
    graph.add_nodes_from((i, {POPULATION: float(p)}) for i, p in enumerate(population))
    graph.add_edges_from((i, j) for i, ns in enumerate(neighbours) for j in ns if i < j)
    return graph


def set_population(graph: nx.Graph, population: Sequence[float] | NDArray[np.floating]) -> None:
    """Replace the population of every node in place, for a graph whose topology is reused."""
    if graph.number_of_nodes() != len(population):
        raise ValueError("population length does not match the graph")
    nx.set_node_attributes(graph, {i: float(p) for i, p in enumerate(population)}, POPULATION)


def edge_array(graph: nx.Graph) -> NDArray[np.int64]:
    return np.array(graph.edges, dtype=np.int64).reshape(-1, 2)


def district_pieces(edges: NDArray[np.int64], assignment: NDArray[np.integer], seats: int) -> list[int]:
    """Number of connected pieces of every district, in district order, using only edges inside a district."""
    same = assignment[edges[:, 0]] == assignment[edges[:, 1]]
    inner = nx.Graph()
    inner.add_nodes_from(range(len(assignment)))
    inner.add_edges_from(edges[same].tolist())
    pieces = np.zeros(seats, dtype=np.int64)
    for comp in nx.connected_components(inner):
        pieces[assignment[next(iter(comp))]] += 1
    return pieces.tolist()
